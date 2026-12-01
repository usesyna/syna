import base64
import json
from pathlib import Path

import pytest
from git_fakes import SECRETS, Recorder, SourceRepo, connect, git, push_request
from syna_connector_git import connector as connector_module
from syna_connector_git import git as git_module
from syna_connector_git.ssh import HostKeyError
from syna_connector_git.webhook import authentic, delivery_id, pushed_branches
from syna_connector_sdk import (
    ConnectorError,
    ItemDelete,
    ItemUpsert,
    WebhookRejectedError,
    WebhookRequest,
)
from syna_connector_sdk.testing import webhook_request

SECRET = SECRETS["webhook_secret"]
BODY = {"ref": "refs/heads/main"}


def signed(header: str, prefix: str = "", secret: str = SECRET) -> WebhookRequest:
    return webhook_request(BODY, secret=secret, signature_header=header, signature_prefix=prefix)


def with_headers(**headers: str) -> WebhookRequest:
    return webhook_request(BODY, headers={k.replace("_", "-"): v for k, v in headers.items()})


# --- Authentication ------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "prefix"),
    [
        ("X-Hub-Signature-256", "sha256="),  # GitHub, Gitea, Forgejo
        ("X-Hub-Signature", "sha256="),  # Bitbucket Cloud and Data Center
        ("X-Gitea-Signature", ""),
        ("X-Forgejo-Signature", ""),
        ("X-Gogs-Signature", ""),
    ],
)
def test_signatures_of_every_host_are_verified(header: str, prefix: str):
    assert authentic(SECRET, signed(header, prefix))
    assert not authentic(SECRET, signed(header, prefix, secret="another-secret"))


def test_a_sha1_signature_is_not_enough():
    assert not authentic(SECRET, signed("X-Hub-Signature", "sha1="))


def test_shared_token_and_basic_authentication():
    assert authentic(SECRET, with_headers(X_Gitlab_Token=SECRET))
    assert not authentic(SECRET, with_headers(X_Gitlab_Token="guess"))
    good = base64.b64encode(f"azure:{SECRET}".encode()).decode()
    bad = base64.b64encode(b"azure:guess").decode()
    assert authentic(SECRET, with_headers(Authorization=f"Basic {good}"))
    assert not authentic(SECRET, with_headers(Authorization=f"Basic {bad}"))
    assert not authentic(SECRET, with_headers(Authorization="Basic !!!"))
    assert not authentic(SECRET, webhook_request(BODY))


async def test_requests_without_the_secret_are_rejected(repo: SourceRepo):
    with pytest.raises(WebhookRejectedError, match="not signed"):
        await connect(repo).webhook(push_request(secret="forged"))
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await connect(repo, secrets={}).webhook(push_request())


# --- Delivery identifiers and payloads -----------------------------------------


def test_delivery_identifiers():
    assert delivery_id(with_headers(X_GitHub_Delivery="abc")) == "x-github-delivery:abc"
    assert delivery_id(with_headers(Idempotency_Key="k1", X_Gitlab_Event_UUID="u1")) == (
        "idempotency-key:k1"
    )
    assert delivery_id(with_headers(X_Request_UUID="b1")) == "x-request-uuid:b1"
    anonymous = webhook_request(BODY)
    assert delivery_id(anonymous).startswith("sha256:")
    assert delivery_id(anonymous) == delivery_id(webhook_request(BODY))


def test_pushed_branches_of_every_host():
    assert pushed_branches({"ref": "refs/heads/main"}) == {"main"}
    assert pushed_branches({"ref": "refs/tags/v1.0"}) == set()
    assert pushed_branches(
        {"changes": [{"refId": "refs/heads/develop"}, {"refId": "refs/tags/v2"}]}
    ) == {"develop"}
    bitbucket_cloud = {
        "push": {
            "changes": [
                {"new": {"type": "branch", "name": "main"}, "old": None},
                {"new": {"type": "tag", "name": "v3"}},
            ]
        }
    }
    assert pushed_branches(bitbucket_cloud) == {"main"}
    azure = {"eventType": "git.push", "resource": {"refUpdates": [{"name": "refs/heads/docs"}]}}
    assert pushed_branches(azure) == {"docs"}
    assert pushed_branches({"zen": "Keep it simple."}) is None
    assert pushed_branches([1, 2]) is None


# --- Bringing the connection up to date ------------------------------------------


async def test_a_push_brings_the_changes_since_the_last_sync(repo: SourceRepo):
    tester = connect(repo)
    first = await tester.pull()
    ids = {item.metadata["path"]: item.external_id for item in first.upserts}
    repo.commit({"docs/onboarding.md": "# First week\n", "docs/notes.txt": None})

    result = await tester.webhook(push_request())
    assert result.delivery_id == "x-github-delivery:d-1"
    upserts = [event.item for event in result.events if isinstance(event, ItemUpsert)]
    deletes = [event.external_id for event in result.events if isinstance(event, ItemDelete)]
    assert [(item.external_id, item.title) for item in upserts] == [
        (ids["docs/onboarding.md"], "First week")
    ]
    assert upserts[0].metadata["commit"] == repo.head()
    assert deletes == [ids["docs/notes.txt"]]
    tester.assert_no_secret_leaked(result)

    # A replayed delivery changes nothing.
    replayed = await tester.webhook(push_request())
    assert replayed.events == ()
    assert tester.replayed == ["x-github-delivery:d-1"]

    # The next sync confirms the same state from its own cursor.
    second = await tester.pull(first.cursor)
    assert [item.external_id for item in second.upserts] == [ids["docs/onboarding.md"]]
    assert second.deletes == [ids["docs/notes.txt"]]


def baseline_file(cache: Path) -> Path:
    return next(cache.glob(f"*/{git_module.BASELINE_FILE}"))


@pytest.mark.parametrize("stale", [False, True])
async def test_unchanged_pull_restores_the_webhook_baseline(
    repo: SourceRepo, cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stale: bool
):
    tester = connect(repo)
    first = await tester.pull()
    if stale:
        baseline_file(cache).write_text('{"scope":"old"}')
    else:
        cache = tmp_path / "empty"
        monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(cache))

    second = await tester.pull(first.cursor)
    assert second.checkpoints == [first.cursor]
    assert not second.upserts
    assert not second.deletes
    baseline = baseline_file(cache)
    assert json.loads(baseline.read_text()) == {
        "commit": repo.head(),
        "scope": first.cursor["scope"],
    }
    assert git(baseline.parent, "rev-parse", git_module.SYNCED_REF) == repo.head()
    repo.commit({"docs/new.md": "# New\n"})
    assert [event.item.title for event in (await tester.webhook(push_request())).events] == ["New"]


@pytest.mark.parametrize(
    "error", [None, OSError, git_module.CacheProblem, ConnectorError, HostKeyError]
)
async def test_baseline_repair_only_records_a_verified_synced_head(
    repo: SourceRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error
):
    tester = connect(repo)
    first = await tester.pull()
    empty = tmp_path / "empty"
    monkeypatch.setenv("SYNA_CONNECTOR_CACHE_DIR", str(empty))
    snapshot = connector_module._snapshot

    async def changed(*args):
        if error:
            raise error("fetch failed")
        repo.commit({"docs/new.md": "# New\n"})
        return await snapshot(*args)

    monkeypatch.setattr(connector_module, "_snapshot", changed)
    if error is HostKeyError:
        with pytest.raises(HostKeyError, match="fetch failed"):
            await tester.pull(first.cursor)
    else:
        assert (await tester.pull(first.cursor)).checkpoints == [first.cursor]
    assert not list(empty.glob(f"*/{git_module.BASELINE_FILE}"))


async def test_pushes_to_other_branches_and_tags_are_ignored(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    tester = connect(repo)
    await tester.pull()
    repo.commit({"docs/new.md": "# New\n"})
    recorder = Recorder()
    monkeypatch.setattr(git_module, "_spawn", recorder)

    tester.config["branch"] = "main"
    other = await tester.webhook(push_request("feature"))
    assert other.events == ()
    assert recorder.calls == []  # Decided from the payload alone.

    tester.config["branch"] = ""
    default_branch = await tester.webhook(push_request("feature", delivery="d-2"))
    assert default_branch.events == ()

    tag = webhook_request(
        {"ref": "refs/tags/v1"},
        headers={"X-Gitea-Delivery": "t-1"},
        secret=SECRET,
        signature_header="X-Gitea-Signature",
    )
    assert (await tester.webhook(tag)).events == ()

    ping = webhook_request(
        {"zen": "hello"},
        headers={"X-GitHub-Event": "ping", "X-GitHub-Delivery": "p-1"},
        secret=SECRET,
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )
    assert (await tester.webhook(ping)).events == ()


async def test_a_gitlab_push_without_branch_details_still_updates(repo: SourceRepo):
    tester = connect(repo)
    await tester.pull()
    repo.commit({"docs/new.md": "# New\n"})
    request = WebhookRequest(
        body=json.dumps({"object_kind": "push"}).encode(),
        headers={"X-Gitlab-Token": SECRET, "Idempotency-Key": "g-1"},
    )
    result = await tester.webhook(request)
    assert [event.item.title for event in result.events] == ["New"]


async def test_without_a_completed_sync_the_push_waits_for_the_next_one(repo: SourceRepo):
    result = await connect(repo).webhook(push_request())
    assert result.events == ()
    assert result.delivery_id == "x-github-delivery:d-1"


async def test_changed_settings_wait_for_the_next_sync(repo: SourceRepo):
    tester = connect(repo)
    await tester.pull()
    repo.commit({"docs/new.md": "# New\n"})
    tester.config.update(code=True, code_paths=["src/**"])
    result = await tester.webhook(push_request())
    assert result.events == ()


async def test_a_large_push_is_left_to_the_next_sync(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    tester = connect(repo)
    await tester.pull()
    repo.commit({f"docs/page-{n}.md": f"# Page {n}\n" for n in range(5)})
    monkeypatch.setattr(connector_module, "WEBHOOK_MAX_CHANGES", 3)
    result = await tester.webhook(push_request())
    assert result.events == ()
    assert "changes too much" in "\n".join(tester.logs)


async def test_a_slow_host_is_left_to_the_next_sync(
    repo: SourceRepo, monkeypatch: pytest.MonkeyPatch
):
    tester = connect(repo)
    await tester.pull()
    repo.commit({"docs/new.md": "# New\n"})
    monkeypatch.setattr(connector_module, "WEBHOOK_BUDGET", 0.000001)
    result = await tester.webhook(push_request())
    assert result.events == ()
    assert "The push is left to the next sync" in "\n".join(tester.logs)


async def test_an_unreachable_host_is_left_to_the_next_sync(tmp_path, repo: SourceRepo):
    tester = connect(f"file://{tmp_path}/missing")
    result = await tester.webhook(push_request())
    assert result.events == ()
    assert "No repository was found" in "\n".join(tester.logs)


def damage_packs(cache: Path) -> None:
    for pack in cache.glob("*/objects/pack/*"):
        pack.chmod(0o600)
        pack.write_bytes(b"not a pack")


async def test_a_damaged_cache_is_left_to_the_next_sync(repo: SourceRepo, cache: Path):
    tester = connect(repo)
    first = await tester.pull()
    repo.commit({"docs/new.md": "# New\n"})
    damage_packs(cache)
    result = await tester.webhook(push_request())
    assert result.events == ()
    assert "The push is left to the next sync" in "\n".join(tester.logs)
    second = await tester.pull(first.cursor)
    assert [item.title for item in second.upserts] == ["New"]


async def test_connections_do_not_share_a_webhook_baseline(repo: SourceRepo):
    first, second = connect(repo), connect(repo)
    await first.pull()
    repo.commit({"docs/new.md": "First connection only"})
    assert not (await second.webhook(push_request())).events
    assert len((await first.webhook(push_request())).events) == 1
