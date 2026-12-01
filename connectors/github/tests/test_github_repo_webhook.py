"""Push, release and repository events."""

import pytest
from github_fakes import (
    API,
    REPO_ID,
    SECRETS,
    add_compare,
    add_files,
    change,
    commit_sha,
    connect_all,
    delivery,
    release,
    repository,
)
from syna_connector_sdk import ItemDelete, ItemUpsert, WebhookRejectedError
from syna_connector_sdk.testing import MockSource

C1, C2 = commit_sha("one"), commit_sha("two")
ZEROS = "0" * 40


def push(**fields):
    payload = {"ref": "refs/heads/main", "before": C1, "after": C2, "deleted": False}
    return delivery("push", {**payload, **fields})


def pushed_source() -> MockSource:
    """A GitHub where the push changed one file of each kind."""
    source = MockSource()
    add_compare(
        source,
        C1,
        C2,
        [
            change("README.md", "# App 2", "modified"),
            change("docs/old.md", "", "removed"),
            change("docs/new.md", "# New", "renamed", previous_filename="docs/older.md"),
            change("src/app.py", "x", "modified"),
        ],
    )
    add_files(source, C2, {"README.md": "# App 2", "docs/new.md": "# New", "src/app.py": "x"})
    return source


async def test_a_push_to_the_branch_updates_the_files_it_changed():
    source = pushed_source()
    run = connect_all(source)
    result = await run.webhook(push())

    assert result.delivery_id
    kinds = [(type(event).__name__, getattr(event, "external_id", None)) for event in result.events]
    assert kinds == [
        ("ItemUpsert", None),
        ("ItemDelete", f"{REPO_ID}:file:docs/old.md"),
        ("ItemDelete", f"{REPO_ID}:file:docs/older.md"),
        ("ItemUpsert", None),
    ]
    readme, renamed = [event.item for event in result.events if isinstance(event, ItemUpsert)]
    assert readme.external_id == f"{REPO_ID}:file:README.md"
    assert readme.title == "App 2"
    assert readme.url == "https://github.com/octo/app/blob/main/README.md"
    assert renamed.external_id == f"{REPO_ID}:file:docs/new.md"
    run.assert_no_secret_leaked(result)


async def test_a_replayed_push_is_applied_once():
    source = pushed_source()
    run = connect_all(source)
    request = push()
    first = await run.webhook(request)
    asked = len(source.requests)
    again = await run.webhook(request)
    assert first.events
    assert again.events == ()
    assert run.replayed == [first.delivery_id]
    # Recognised before GitHub is asked anything again.
    assert len(source.requests) == asked


async def test_a_push_is_described_like_the_sync_describes_the_same_file():
    run = connect_all(pushed_source(), releases=False)
    pushed = await run.webhook(push())

    from github_fakes import add_branch, github

    source = github()
    add_branch(source, C2)
    add_files(source, C2, {"README.md": "# App 2"})
    pulled = await connect_all(source, releases=False, issues=False, pull_requests=False).pull()
    assert pushed.events[0].item == pulled.upserts[0]


async def test_pushes_to_other_branches_and_branch_changes_are_ignored():
    for fields in (
        {"ref": "refs/heads/feature"},
        {"ref": "refs/tags/v1"},
        {"deleted": True},
        {"before": ZEROS},
    ):
        source = pushed_source()
        result = await connect_all(source).webhook(push(**fields))
        assert result.events == ()
        assert source.requests == []


async def test_the_chosen_branch_decides_which_pushes_count():
    source = pushed_source()
    other = await connect_all(source, branch="docs").webhook(push())
    assert other.events == ()
    assert source.requests == []

    source = pushed_source()
    chosen = await connect_all(source, branch="docs").webhook(push(ref="refs/heads/docs"))
    assert len(chosen.events) == 4
    assert chosen.events[0].item.metadata["branch"] == "docs"


async def test_a_default_branch_that_is_not_main():
    request = push(ref="refs/heads/trunk", repository=repository(default_branch="trunk"))
    result = await connect_all(pushed_source()).webhook(request)
    assert len(result.events) == 4


@pytest.mark.parametrize(
    ("settings", "fields"),
    [
        ({}, {"repository": repository("octo/other", 99)}),
        ({"documentation": False}, {}),
        ({"code": True, "documentation": False}, {}),
        ({"private_repositories": "skip"}, {"repository": repository(private=True)}),
    ],
    ids=["other repository", "files not imported", "code without paths", "private and skipped"],
)
async def test_pushes_that_do_not_concern_the_connection_are_ignored(settings, fields):
    source = pushed_source()
    result = await connect_all(source, **settings).webhook(push(**fields))
    assert result.events == ()
    assert source.requests == []


async def test_a_push_to_a_private_repository_follows_the_private_setting():
    restricted = await connect_all(pushed_source(), private_repositories="restricted").webhook(
        push(repository=repository(private=True))
    )
    assert all(
        event.item.restricted for event in restricted.events if isinstance(event, ItemUpsert)
    )

    skipped_source = pushed_source()
    skipped = await connect_all(skipped_source, private_repositories="skip").webhook(
        push(repository=repository(private=True))
    )
    assert skipped.events == ()
    assert skipped_source.requests == []

    usual = await connect_all(pushed_source()).webhook(push(repository=repository(private=True)))
    assert not any(event.item.restricted for event in usual.events if isinstance(event, ItemUpsert))


async def test_a_push_keeps_the_files_within_the_cap_in_path_order():
    source = MockSource()
    add_compare(
        source,
        C1,
        C2,
        [change("docs/0.md", "# Zero"), change("docs/b.md", "# B 2", "modified")],
    )
    add_files(source, C2, {"docs/0.md": "# Zero", "docs/a.md": "# A", "docs/b.md": "# B 2"})
    result = await connect_all(source, max_files_per_repository=1).webhook(push())

    upserts = [event.item.external_id for event in result.events if isinstance(event, ItemUpsert)]
    deletes = [event.external_id for event in result.events if isinstance(event, ItemDelete)]
    assert upserts == [f"{REPO_ID}:file:docs/0.md"]
    assert f"{REPO_ID}:file:docs/a.md" in deletes
    assert f"{REPO_ID}:file:docs/b.md" in deletes
    # One listing of the tree; unchanged files are not downloaded.
    reads = [request.url.path for request in source.requests]
    assert len([path for path in reads if "/git/trees/" in path]) == 1
    assert len([path for path in reads if "/git/blobs/" in path]) == 1


async def test_a_push_that_cannot_be_compared_is_left_to_the_next_sync():
    source = MockSource()
    source.add("GET", f"{API}/repos/octo/app/compare/{C1}...{C2}", status=404, json={})
    assert (await connect_all(source).webhook(push())).events == ()

    diverged = MockSource()
    add_compare(diverged, C1, C2, [change("README.md", "x", "modified")], status="behind")
    assert (await connect_all(diverged).webhook(push())).events == ()


async def test_a_push_met_by_a_rate_limit_does_not_fail_the_delivery():
    source = MockSource()
    source.add(
        "GET",
        f"{API}/repos/octo/app/compare/{C1}...{C2}",
        status=429,
        headers={"Retry-After": "3600"},
    )
    run = connect_all(source)
    result = await run.webhook(push())
    assert result.events == ()
    assert any("was not applied" in line for line in run.logs)


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Hub-Signature-256": "sha256=" + "1" * 64}],
)
async def test_an_unsigned_or_wrongly_signed_push_is_rejected_before_any_request(headers):
    from syna_connector_sdk import WebhookRequest

    genuine = push()
    request = WebhookRequest(
        body=genuine.body,
        headers={"X-GitHub-Event": "push", "X-GitHub-Delivery": "d-9", **headers},
    )
    source = pushed_source()
    with pytest.raises(WebhookRejectedError):
        await connect_all(source).webhook(request)
    assert source.requests == []

    forged = delivery(
        "push", {"ref": "refs/heads/main", "before": C1, "after": C2}, secret="guessed"
    )
    with pytest.raises(WebhookRejectedError):
        await connect_all(source).webhook(forged)
    assert source.requests == []
    assert SECRETS["webhook_secret"] not in genuine.body.decode()


async def test_a_published_release_is_imported_and_an_edited_one_is_updated():
    run = connect_all(MockSource())
    published = await run.webhook(
        delivery("release", {"action": "published", "release": release(7)}, delivery_id="r-1")
    )
    (event,) = published.events
    assert event.item.external_id == f"{REPO_ID}:release:7"
    assert event.item.title == "Release v1.0.0"
    assert run.source.requests == []

    edited = await run.webhook(
        delivery(
            "release",
            {"action": "edited", "release": release(7, body="New notes")},
            delivery_id="r-2",
        )
    )
    assert edited.events[0].item.body == "New notes"


async def test_deleted_and_unpublished_releases_are_removed_and_drafts_are_ignored():
    run = connect_all(MockSource())
    for number, action in enumerate(("deleted", "unpublished")):
        result = await run.webhook(
            delivery(
                "release", {"action": action, "release": release(7)}, delivery_id=f"r-{number}"
            )
        )
        assert result.events == (ItemDelete(f"{REPO_ID}:release:7"),)

    draft = await run.webhook(
        delivery("release", {"action": "created", "release": release(8, draft=True)})
    )
    assert draft.events == ()


async def test_release_events_follow_the_settings():
    payload = {"action": "published", "release": release(7)}
    assert (
        await connect_all(MockSource(), releases=False).webhook(delivery("release", payload))
    ).events == ()
    restricted = await connect_all(MockSource(), private_repositories="restricted").webhook(
        delivery("release", {**payload, "repository": repository(private=True)})
    )
    assert restricted.events[0].item.restricted is True
    skipped = await connect_all(MockSource(), private_repositories="skip").webhook(
        delivery("release", {**payload, "repository": repository(private=True)})
    )
    assert skipped.events == ()


def repository_event(action: str, **fields):
    return delivery("repository", {"action": action, "repository": repository(**fields)})


async def test_a_repository_that_turns_private_or_is_deleted_loses_everything_at_once():
    gone = (ItemDelete(f"{REPO_ID}#", prefix=True), ItemDelete(f"{REPO_ID}:", prefix=True))
    for mode in ("restricted", "skip"):
        run = connect_all(MockSource(), private_repositories=mode)
        result = await run.webhook(repository_event("privatized", private=True))
        # What comes back is imported again by the next sync, as the setting says.
        assert result.events == gone
        assert run.source.requests == []

    deleted = await connect_all(MockSource()).webhook(repository_event("deleted"))
    assert deleted.events == gone


async def test_other_repository_changes_need_no_immediate_action():
    run = connect_all(MockSource(), private_repositories="restricted")
    assert (await run.webhook(repository_event("publicized"))).events == ()
    renamed = delivery("repository", {"action": "renamed", "repository": repository("octo/new")})
    assert (await run.webhook(renamed)).events == ()
    usual = await connect_all(MockSource()).webhook(repository_event("privatized", private=True))
    assert usual.events == ()
    other = delivery("repository", {"action": "deleted", "repository": repository("octo/x", 5)})
    assert (await connect_all(MockSource()).webhook(other)).events == ()


async def test_release_events_of_repositories_outside_the_connection_are_ignored():
    outside = {"repository": repository("octo/other", 77)}
    result = await connect_all(MockSource()).webhook(
        delivery("release", {"action": "published", "release": release(1), **outside})
    )
    assert result.events == ()
