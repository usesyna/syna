import hashlib

import pytest
from github_fakes import (
    REPO_ID,
    SECRETS,
    comment,
    connect,
    delivery,
    github,
    issue,
    repository,
)
from syna_connector_github import GitHubConnector
from syna_connector_sdk import ItemDelete, ItemUpsert, WebhookRejectedError, WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request


def receiver(**config) -> ConnectorTester:
    return connect(MockSource(), **config)


async def test_issue_event_becomes_an_upsert():
    run = receiver()
    request = delivery("issues", {"action": "opened", "issue": issue(1)})
    result = await run.webhook(request)
    # The delivery of GitHub, as recorded before, and the signed body, for a replay.
    assert result.delivery_id == request.header("X-GitHub-Delivery")
    assert result.replay_key == f"sha256:{hashlib.sha256(request.body).hexdigest()}"
    (event,) = result.events
    assert isinstance(event, ItemUpsert)
    assert event.item.external_id == f"{REPO_ID}#1"
    assert event.item.type == "issue"
    assert event.item.title == "Title 1"
    assert run.source.requests == []
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_an_issue_identically():
    pulled = await connect(github(issues=[issue(1, state="closed")]), comments=False).pull()
    pushed = await receiver().webhook(
        delivery("issues", {"action": "closed", "issue": issue(1, state="closed")})
    )
    assert pushed.events[0].item == pulled.upserts[0]


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Hub-Signature-256": "sha256=" + "0" * 64},
        {"X-Hub-Signature-256": "not-a-signature"},
        {"X-Hub-Signature": "sha1=7d38cdd689735b008b3c702edd92eea23791c5f6"},
    ],
)
async def test_bad_or_missing_signature_is_rejected(headers):
    request = WebhookRequest(
        body=b'{"action": "opened"}',
        headers={"X-GitHub-Event": "issues", "X-GitHub-Delivery": "d-1", **headers},
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 401
    assert "does not match" in raised.value.message


async def test_signature_made_with_another_secret_is_rejected():
    request = delivery("issues", {"action": "opened", "issue": issue(1)}, secret="guessed")
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(request)


async def test_tampered_body_is_rejected():
    genuine = delivery("issues", {"action": "opened", "issue": issue(1)})
    forged = WebhookRequest(
        body=genuine.body.replace(b"Title 1", b"Title X"), headers=genuine.headers
    )
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(forged)


async def test_nothing_is_accepted_without_a_webhook_secret():
    run = ConnectorTester(
        GitHubConnector(),
        config={"repositories": ["octo/app"]},
        secrets={"access_token": SECRETS["access_token"]},
    )
    # Signed with an empty key, the best guess of someone who knows no secret is set.
    request = delivery("issues", {"action": "opened", "issue": issue(1)}, secret="")
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await run.webhook(request)


async def test_replayed_delivery_has_no_effect():
    run = receiver()
    request = delivery("issues", {"action": "opened", "issue": issue(1)}, delivery_id="d-42")
    first = await run.webhook(request)
    second = await run.webhook(request)
    assert len(first.events) == 1
    assert second.events == ()
    assert second.delivery_id == first.delivery_id
    assert run.replayed == [first.delivery_id]


async def test_a_signed_body_replayed_under_another_delivery_id_has_no_effect():
    run = receiver()
    request = delivery("issues", {"action": "opened", "issue": issue(1)}, delivery_id="d-42")
    first = await run.webhook(request)
    # The delivery header is not signed: whoever saw the request can change it.
    replayed = WebhookRequest(
        body=request.body, headers={**request.headers, "X-GitHub-Delivery": "d-43"}
    )
    second = await run.webhook(replayed)
    assert len(first.events) == 1
    assert second.events == ()

    changed = delivery("issues", {"action": "edited", "issue": issue(1)}, delivery_id="d-44")
    assert len((await run.webhook(changed)).events) == 1


async def test_delivery_identifier_is_required():
    request = webhook_request(
        {"zen": "Keep it logically awesome."},
        headers={"X-GitHub-Event": "ping"},
        secret=SECRETS["webhook_secret"],
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400


async def test_ping_is_acknowledged_without_events():
    result = await receiver().webhook(
        delivery("ping", {"zen": "Keep it logically awesome.", "hook_id": 1})
    )
    assert result.events == ()
    assert result.delivery_id


@pytest.mark.parametrize("action", ["deleted", "transferred"])
async def test_deleted_or_transferred_issue_is_removed(action):
    result = await receiver().webhook(delivery("issues", {"action": action, "issue": issue(7)}))
    assert result.events == (ItemDelete(f"{REPO_ID}#7"),)


async def test_comment_events():
    run = receiver()
    created = await run.webhook(
        delivery(
            "issue_comment",
            {"action": "created", "issue": issue(1), "comment": comment(900, 1)},
            delivery_id="d-1",
        )
    )
    (event,) = created.events
    assert event.item.external_id == f"{REPO_ID}#comment-900"
    assert event.item.type == "comment"
    assert event.item.parent_external_id == f"{REPO_ID}#1"
    assert event.item.body == "Comment 900"

    deleted = await run.webhook(
        delivery(
            "issue_comment",
            {"action": "deleted", "issue": issue(1), "comment": comment(900, 1)},
            delivery_id="d-2",
        )
    )
    assert deleted.events == (ItemDelete(f"{REPO_ID}#comment-900"),)


async def test_pull_request_event_matches_the_pulled_item():
    listed = issue(2, pull_request=True, state="closed", draft=False)
    listed["pull_request"] = {"merged_at": "2026-02-01T09:30:00Z"}
    pulled = await connect(github(issues=[listed]), comments=False).pull()

    # The pull_request event carries the pull request in its own shape.
    pushed_shape = issue(2, state="closed", draft=False, merged=True)
    pushed_shape["html_url"] = "https://github.com/octo/app/pull/2"
    pushed_shape["merged_at"] = "2026-02-01T09:30:00Z"
    pushed = await receiver().webhook(
        delivery("pull_request", {"action": "closed", "pull_request": pushed_shape})
    )

    (event,) = pushed.events
    assert event.item.type == "pull_request"
    assert event.item.metadata["merged"] is True
    assert event.item.metadata["merged_at"]
    assert event.item == pulled.upserts[0]


async def test_pull_request_event_tells_its_branch():
    opened = issue(3, state="open", draft=False, head={"ref": "ada/task-12-login"})
    pushed = await receiver().webhook(
        delivery("pull_request", {"action": "opened", "pull_request": opened})
    )
    assert pushed.events[0].item.metadata["branch"] == "ada/task-12-login"


async def test_events_outside_the_import_scope_are_ignored():
    opened = {"action": "opened", "issue": issue(1)}
    pr_comment = {
        "action": "created",
        "issue": issue(2, pull_request=True),
        "comment": comment(901, 2, on_pull_request=True),
    }
    other_repository = {**opened, "repository": repository("octo/other", 99)}

    assert (await receiver(issues=False).webhook(delivery("issues", opened))).events == ()
    assert (await receiver().webhook(delivery("issues", other_repository))).events == ()
    assert (await receiver().webhook(delivery("push", {"ref": "refs/heads/main"}))).events == ()
    assert (
        await receiver(pull_requests=False).webhook(delivery("issue_comment", pr_comment))
    ).events == ()
    assert (
        await receiver(comments=False).webhook(delivery("issue_comment", pr_comment))
    ).events == ()
    assert (
        await receiver(pull_requests=False).webhook(
            delivery("pull_request", {"action": "opened", "pull_request": issue(2)})
        )
    ).events == ()
    assert len((await receiver().webhook(delivery("issue_comment", pr_comment))).events) == 1


async def test_repository_names_are_compared_without_case():
    result = await receiver(repositories=["Octo/App"]).webhook(
        delivery("issues", {"action": "opened", "issue": issue(1)})
    )
    assert len(result.events) == 1


@pytest.mark.parametrize("body", [b"not json", b'{"action": "opened"}', b"[1, 2]"])
async def test_authentic_but_malformed_requests_are_refused(body):
    request = webhook_request(
        body,
        headers={"X-GitHub-Event": "issues", "X-GitHub-Delivery": "d-1"},
        secret=SECRETS["webhook_secret"],
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400
