import time

import pytest
from linear_fakes import (
    CONFIG,
    SECRETS,
    comment,
    connect,
    delivery,
    issue,
    linear,
    operations,
    payload,
    team,
)
from syna_connector_linear import LinearConnector
from syna_connector_sdk import ItemDelete, ItemUpsert, WebhookRejectedError, WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

SECRET = SECRETS["webhook_secret"]


def receiver(source: MockSource | None = None, **config) -> ConnectorTester:
    return connect(source or MockSource(), **config)


def issue_event(action: str = "update", number: int = 1, **extra):
    data = {
        "id": f"issue-eng-{number}",
        "teamId": "team-eng",
        "team": {"id": "team-eng", "key": "ENG"},
    }
    return payload("Issue", action, data, **extra)


def comment_event(action: str = "create", number: int = 1, **data):
    return payload("Comment", action, {"id": f"comment-{number}", "issueId": "issue-eng-1", **data})


async def test_issue_event_reads_the_issue_and_becomes_an_upsert():
    source = linear([issue(1)])
    run = receiver(source)
    result = await run.webhook(delivery(issue_event("create")))

    assert result.delivery_id == "8a1f64f0-3c35-4d6c-9c84-5c0e9d8f3a10"
    (event,) = result.events
    assert isinstance(event, ItemUpsert)
    assert event.item.external_id == "issue-eng-1"
    assert event.item.body == "Description 1"
    assert operations(source, "Issue") == [{"id": "issue-eng-1"}]
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_an_issue_and_a_comment_identically():
    pulled = await connect(linear([issue(1)], [comment(1)])).pull()
    source = linear([issue(1)], [comment(1)])
    run = receiver(source)
    pushed_issue = await run.webhook(delivery(issue_event("update")))
    pushed_comment = await run.webhook(delivery(comment_event("update"), delivery_id="d-2"))
    assert pushed_issue.events[0].item == pulled.upserts[0]
    assert pushed_comment.events[0].item == pulled.upserts[1]


async def test_removed_issues_and_comments_are_deleted_without_reading():
    run = receiver()
    issue_gone = await run.webhook(delivery(issue_event("remove")))
    comment_gone = await run.webhook(delivery(comment_event("remove"), delivery_id="d-2"))
    assert issue_gone.events == (ItemDelete("issue-eng-1"),)
    assert comment_gone.events == (ItemDelete("comment-comment-1"),)
    assert run.source.requests == []


async def test_an_issue_that_cannot_be_read_any_more_is_deleted():
    result = await receiver(linear([])).webhook(delivery(issue_event("update")))
    assert result.events == (ItemDelete("issue-eng-1"),)


async def test_an_archived_issue_is_deleted():
    source = linear([issue(1, archivedAt="2026-03-01T00:00:00.000Z")])
    result = await receiver(source).webhook(delivery(issue_event("update")))
    assert result.events == (ItemDelete("issue-eng-1"),)


async def test_events_of_other_teams_are_dropped_without_reading():
    other = payload("Issue", "create", {"id": "issue-web-1", "team": {"key": "WEB"}})
    run = receiver()
    result = await run.webhook(delivery(other))
    assert result.events == ()
    assert run.source.requests == []


async def test_an_update_that_changes_the_team_may_be_a_move_out_of_the_connection():
    moved = payload(
        "Issue",
        "update",
        {"id": "issue-web-1", "team": {"key": "WEB"}},
        updatedFrom={"teamId": "team-eng"},
    )
    result = await receiver().webhook(delivery(moved))
    assert result.events == (ItemDelete("issue-web-1"),)


async def test_an_issue_read_from_another_team_is_deleted():
    # The payload carries no team: the issue read shows it left the connection.
    source = linear([issue(1, key="WEB")], teams=[team("ENG"), team("WEB")])
    bare = payload("Issue", "update", {"id": "issue-web-1"})
    result = await receiver(source).webhook(delivery(bare))
    assert result.events == (ItemDelete("issue-web-1"),)


async def test_comment_events_read_the_comment():
    source = linear([issue(1)], [comment(1)])
    result = await receiver(source).webhook(delivery(comment_event("create")))
    assert result.events[0].item.external_id == "comment-comment-1"
    assert result.events[0].item.parent_external_id == "issue-eng-1"
    assert operations(source, "Comment") == [{"id": "comment-1"}]


async def test_comment_events_do_nothing_when_comments_are_left_out():
    run = receiver(comments=False)
    result = await run.webhook(delivery(comment_event("create")))
    assert result.events == ()
    assert run.source.requests == []


async def test_a_comment_that_is_gone_is_deleted():
    result = await receiver(linear([], [])).webhook(delivery(comment_event("update")))
    assert result.events == (ItemDelete("comment-comment-1"),)


async def test_comments_on_something_else_than_an_issue_are_ignored():
    odd = comment(1)
    odd["issue"] = None
    result = await receiver(linear([], [odd])).webhook(delivery(comment_event("create")))
    assert result.events == ()


async def test_private_teams_follow_the_setting():
    private = linear(
        [issue(1, visibility="private")],
        [comment(1, visibility="private")],
    )
    for name, event in (("issue", issue_event("update")), ("comment", comment_event("create"))):
        skipped = await receiver(private).webhook(delivery(event, delivery_id=f"skip-{name}"))
        imported = await receiver(private, restricted_content="import").webhook(
            delivery(event, delivery_id=f"import-{name}")
        )
        assert isinstance(skipped.events[0], ItemDelete)
        assert imported.events[0].item.restricted is True


@pytest.mark.parametrize(
    "headers",
    [{}, {"Linear-Signature": "0" * 64}, {"Linear-Signature": "not-a-signature"}],
)
async def test_bad_or_missing_signature_is_rejected(headers):
    request = WebhookRequest(
        body=b'{"type": "Issue", "action": "remove", "data": {"id": "x"}}',
        headers={"Linear-Delivery": "d-1", **headers},
    )
    run = receiver()
    with pytest.raises(WebhookRejectedError) as raised:
        await run.webhook(request)
    assert raised.value.status_code == 401
    assert "does not match" in raised.value.message
    assert run.source.requests == []


async def test_signature_made_with_another_secret_is_rejected():
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(delivery(issue_event("remove"), secret="guessed"))


async def test_tampered_body_is_rejected():
    genuine = delivery(issue_event("remove"))
    forged = WebhookRequest(
        body=genuine.body.replace(b"issue-eng-1", b"issue-eng-9"), headers=genuine.headers
    )
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(forged)


async def test_signature_follows_the_documented_scheme():
    # Linear signs the raw body with HMAC-SHA256 and sends the bare lowercase hex digest.
    body = b'{"action":"remove","type":"Issue","data":{"id":"x"}}'
    request = webhook_request(
        body,
        headers={"Linear-Delivery": "d-1"},
        secret=SECRET,
        signature_header="Linear-Signature",
    )
    assert len(request.header("Linear-Signature")) == 64
    result = await receiver().webhook(request)
    assert result.events == (ItemDelete("x"),)
    upper = WebhookRequest(
        body=body,
        headers={**request.headers, "Linear-Signature": request.header("Linear-Signature").upper()},
    )
    assert (await receiver().webhook(upper)).events == (ItemDelete("x"),)


async def test_nothing_is_accepted_without_a_webhook_secret():
    run = ConnectorTester(LinearConnector(), config=CONFIG, secrets={"api_key": SECRETS["api_key"]})
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await run.webhook(delivery(issue_event("remove"), secret=""))


async def test_replayed_delivery_has_no_effect():
    run = receiver()
    request = delivery(issue_event("remove"), delivery_id="d-42")
    first = await run.webhook(request)
    second = await run.webhook(request)
    assert first.events == (ItemDelete("issue-eng-1"),)
    assert second.events == ()
    assert second.delivery_id == "d-42"


async def test_stale_or_future_timestamps_are_rejected():
    for offset in (-61_000, 61_000, -3_600_000):
        stamp = int(time.time() * 1000) + offset
        with pytest.raises(WebhookRejectedError, match="too old") as raised:
            await receiver().webhook(delivery(issue_event("remove", stamp=stamp)))
        assert raised.value.status_code == 401


async def test_a_timestamp_inside_the_minute_is_accepted():
    stamp = int(time.time() * 1000) - 30_000
    result = await receiver().webhook(delivery(issue_event("remove", stamp=stamp)))
    assert result.events == (ItemDelete("issue-eng-1"),)


async def test_a_payload_without_a_timestamp_is_still_checked_by_its_signature():
    body = issue_event("remove")
    del body["webhookTimestamp"]
    result = await receiver().webhook(delivery(body))
    assert result.events == (ItemDelete("issue-eng-1"),)


async def test_a_garbled_timestamp_is_rejected():
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(delivery(issue_event("remove", webhookTimestamp="soon")))
    assert raised.value.status_code == 400


async def test_delivery_without_identifier_is_refused():
    genuine = delivery(issue_event("remove"))
    headers = {k: v for k, v in genuine.headers.items() if k != "linear-delivery"}
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(WebhookRequest(body=genuine.body, headers=headers))
    assert raised.value.status_code == 400
    assert "Linear-Delivery" in raised.value.message


async def test_other_events_are_acknowledged_and_ignored():
    run = receiver()
    for number, (kind, action) in enumerate(
        (("Project", "update"), ("Issue", "archive"), ("IssueLabel", "create"))
    ):
        result = await run.webhook(
            delivery(payload(kind, action, {"id": "x"}), delivery_id=f"d-{number}")
        )
        assert result.events == ()
        assert result.delivery_id == f"d-{number}"
    assert run.source.requests == []


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"type": "Issue"}', b'{"data": []}'])
async def test_payloads_that_are_not_linear_events_are_rejected(body):
    request = webhook_request(
        body,
        headers={"Linear-Delivery": "d-1"},
        secret=SECRET,
        signature_header="Linear-Signature",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400


async def test_an_event_without_an_id_is_rejected():
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(delivery(payload("Issue", "update", {})))
