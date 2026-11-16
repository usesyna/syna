import pytest
from jira_fakes import (
    API,
    CONFIG,
    FIELDS,
    SECRETS,
    SPRINT_FIELD,
    comment,
    connect,
    delivery,
    event_payload,
    issue,
    jira,
)
from syna_connector_jira import JiraConnector
from syna_connector_sdk import ItemDelete, ItemUpsert, WebhookRejectedError, WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

ISSUE = f"{API}/issue/20001"
COMMENT = f"{API}/issue/20001/comment/900"


def receiver(source: MockSource | None = None, **config) -> ConnectorTester:
    return connect(source or MockSource(), **config)


def site_with_issue(data: dict | None = None) -> MockSource:
    source = MockSource()
    source.add("GET", f"{API}/field", json=FIELDS)
    source.add("GET", ISSUE, json=data or issue(1))
    return source


def comment_event(event: str = "comment_created", **comment_fields) -> dict:
    # The payload carries the comment body in wiki markup; only its id is read.
    return event_payload(event, comment={"id": "900", "body": "*bold*", **comment_fields})


async def test_issue_event_reads_the_issue_and_becomes_an_upsert():
    source = site_with_issue(issue(1, **{SPRINT_FIELD: [{"name": "Sprint 5"}]}))
    run = receiver(source)
    result = await run.webhook(delivery(event_payload("jira:issue_created")))

    assert result.delivery_id == "0e5a5d4c-8d1b-4c39-9f3a-2f1c0b7a4e11"
    (event,) = result.events
    assert isinstance(event, ItemUpsert)
    assert event.item.external_id == "20001"
    assert event.item.body == "Description 1"
    assert event.item.metadata["sprint"] == "Sprint 5"
    fields = dict(source.requests[-1].url.params)["fields"].split(",")
    assert "description" in fields
    assert SPRINT_FIELD in fields
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_an_issue_identically():
    pulled = await connect(jira([issue(1)]), comments=False).pull()
    pushed = await receiver(site_with_issue()).webhook(
        delivery(event_payload("jira:issue_updated"))
    )
    assert pushed.events[0].item == pulled.upserts[0]


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Hub-Signature": "sha256=" + "0" * 64},
        {"X-Hub-Signature": "not-a-signature"},
        {"X-Hub-Signature": "sha1=7d38cdd689735b008b3c702edd92eea23791c5f6"},
    ],
)
async def test_bad_or_missing_signature_is_rejected(headers):
    request = WebhookRequest(
        body=b'{"webhookEvent": "jira:issue_deleted"}',
        headers={"X-Atlassian-Webhook-Identifier": "d-1", **headers},
    )
    run = receiver()
    with pytest.raises(WebhookRejectedError) as raised:
        await run.webhook(request)
    assert raised.value.status_code == 401
    assert "does not match" in raised.value.message
    assert run.source.requests == []


async def test_signature_made_with_another_secret_is_rejected():
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(delivery(event_payload("jira:issue_deleted"), secret="guessed"))


async def test_tampered_body_is_rejected():
    genuine = delivery(event_payload("jira:issue_deleted"))
    forged = WebhookRequest(
        body=genuine.body.replace(b"DOCS-1", b"DOCS-9"), headers=genuine.headers
    )
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(forged)


async def test_signature_follows_the_atlassian_example():
    # The example of the Jira webhook documentation: the signature is accepted, and the
    # body, which is not a Jira event, is refused only after it.
    request = WebhookRequest(
        body=b"Hello World!",
        headers={
            "X-Hub-Signature": (
                "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"
            ),
            "X-Atlassian-Webhook-Identifier": "d-1",
        },
    )
    run = ConnectorTester(
        JiraConnector(),
        config=CONFIG,
        secrets={**SECRETS, "webhook_secret": "It's a Secret to Everybody"},
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await run.webhook(request)
    assert raised.value.status_code == 400


async def test_nothing_is_accepted_without_a_webhook_secret():
    run = ConnectorTester(
        JiraConnector(),
        config=CONFIG,
        secrets={"email": SECRETS["email"], "api_token": SECRETS["api_token"]},
    )
    request = delivery(event_payload("jira:issue_deleted"), secret="")
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await run.webhook(request)


async def test_replayed_delivery_has_no_effect():
    run = receiver()
    request = delivery(event_payload("jira:issue_deleted"), delivery_id="d-42")
    first = await run.webhook(request)
    second = await run.webhook(request)
    assert first.events == (ItemDelete("20001"),)
    assert second.events == ()
    assert second.delivery_id == "d-42"
    assert run.replayed == ["d-42"]

    again = delivery(event_payload("jira:issue_deleted"), delivery_id="d-43")
    assert len((await run.webhook(again)).events) == 1


async def test_delivery_identifier_is_required():
    request = webhook_request(
        event_payload("jira:issue_deleted"),
        secret=SECRETS["webhook_secret"],
        signature_header="X-Hub-Signature",
        signature_prefix="sha256=",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400


async def test_deleted_issue_is_removed_without_asking_jira():
    run = receiver()
    result = await run.webhook(delivery(event_payload("jira:issue_deleted")))
    assert result.events == (ItemDelete("20001"),)
    assert run.source.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 404, "json": {"errorMessages": ["Issue does not exist"]}},
        {"json": issue(1, security={"id": "10100", "name": "Staff only"})},
    ],
    ids=["gone", "restricted"],
)
async def test_an_issue_that_cannot_be_read_any_more_is_removed(answer):
    source = MockSource()
    source.add("GET", f"{API}/field", json=FIELDS)
    source.add("GET", ISSUE, **answer)
    result = await receiver(source).webhook(delivery(event_payload("jira:issue_updated")))
    assert result.events == (ItemDelete("20001"),)


async def test_comment_events():
    source = MockSource()
    source.add("GET", ISSUE, json={"id": "20001", "key": "DOCS-1", "fields": {"security": None}})
    source.add("GET", COMMENT, json=comment(900))
    run = receiver(source)

    for event, delivery_id in (("comment_created", "d-1"), ("comment_updated", "d-2")):
        result = await run.webhook(delivery(comment_event(event), delivery_id=delivery_id))
        (upsert,) = result.events
        assert upsert.item.external_id == "20001#comment-900"
        assert upsert.item.type == "comment"
        assert upsert.item.parent_external_id == "20001"
        assert upsert.item.body == "Comment 900"
    assert dict(source.requests[0].url.params) == {"fields": "security"}

    deleted = await run.webhook(delivery(comment_event("comment_deleted"), delivery_id="d-3"))
    assert deleted.events == (ItemDelete("20001#comment-900"),)
    assert len(source.requests) == 4


async def test_webhook_and_pull_describe_a_comment_identically():
    pulled = await connect(jira([issue(1, comments=[comment(900)])])).pull()
    source = MockSource()
    source.add("GET", ISSUE, json={"id": "20001", "key": "DOCS-1", "fields": {}})
    source.add("GET", COMMENT, json=comment(900))
    pushed = await receiver(source).webhook(delivery(comment_event()))
    assert pushed.events[0].item == pulled.upserts[1]


@pytest.mark.parametrize(
    ("issue_answer", "comment_answer"),
    [
        ({"json": {"id": "20001", "fields": {"security": {"id": "1"}}}}, None),
        ({"status": 404}, None),
        ({"json": {"id": "20001", "fields": {}}}, {"status": 404}),
        (
            {"json": {"id": "20001", "fields": {}}},
            {"json": comment(900, visibility={"type": "group", "value": "staff"})},
        ),
    ],
    ids=["restricted-issue", "issue-gone", "comment-gone", "restricted-comment"],
)
async def test_comments_that_cannot_be_shown_are_removed(issue_answer, comment_answer):
    source = MockSource()
    source.add("GET", ISSUE, **issue_answer)
    if comment_answer:
        source.add("GET", COMMENT, **comment_answer)
    result = await receiver(source).webhook(delivery(comment_event()))
    assert result.events == (ItemDelete("20001#comment-900"),)


async def test_events_outside_the_import_scope_are_ignored():
    run = receiver()
    other_project = event_payload("jira:issue_updated", key="OPS")
    assert (await run.webhook(delivery(other_project, delivery_id="d-1"))).events == ()
    version = {"webhookEvent": "jira:version_created", "version": {"id": "1"}}
    assert (await run.webhook(delivery(version, delivery_id="d-2"))).events == ()
    no_comments = receiver(comments=False)
    assert (await no_comments.webhook(delivery(comment_event()))).events == ()
    assert run.source.requests == []
    assert no_comments.source.requests == []


async def test_an_issue_moved_out_of_the_imported_projects_is_removed():
    moved = event_payload(
        "jira:issue_updated",
        key="OPS",
        changelog={"items": [{"field": "project", "fromString": "DOCS", "toString": "OPS"}]},
    )
    result = await receiver().webhook(delivery(moved))
    assert result.events == (ItemDelete("20001"),)


async def test_project_falls_back_to_the_issue_key():
    payload = event_payload("jira:issue_deleted")
    del payload["issue"]["fields"]
    result = await receiver().webhook(delivery(payload))
    assert result.events == (ItemDelete("20001"),)


@pytest.mark.parametrize(
    "body",
    [b"not json", b'{"webhookEvent": "jira:issue_updated"}', b"[1, 2]", b'{"issue": {}}'],
)
async def test_authentic_but_malformed_requests_are_refused(body):
    request = webhook_request(
        body,
        headers={"X-Atlassian-Webhook-Identifier": "d-1"},
        secret=SECRETS["webhook_secret"],
        signature_header="X-Hub-Signature",
        signature_prefix="sha256=",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400
