import pytest
from confluence_fakes import (
    API,
    CONFIG,
    SECRETS,
    comment,
    confluence,
    connect,
    delivery,
    event_payload,
    page,
    restrictions,
)
from syna_connector_confluence import ConfluenceConnector
from syna_connector_sdk import ItemDelete, ItemUpsert, WebhookRejectedError, WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

SECRET = SECRETS["webhook_secret"]


def receiver(source: MockSource | None = None, **config) -> ConnectorTester:
    return connect(source or MockSource(), **config)


async def test_page_event_reads_the_page_and_becomes_an_upsert():
    source = confluence([page(1, ancestors=[])])
    run = receiver(source)
    result = await run.webhook(delivery(event_payload("page_created")))

    assert result.delivery_id == "0e5a5d4c-8d1b-4c39-9f3a-2f1c0b7a4e11"
    (event,) = result.events
    assert isinstance(event, ItemUpsert)
    assert event.item.external_id == "30001"
    assert event.item.body == "Body 1"
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_a_page_and_a_comment_identically():
    remark = comment(1, on=1)
    pulled = await connect(confluence([page(1)], [remark])).pull()

    source = confluence([page(1)])
    source.add("GET", f"{API}/content/40001", json=remark)
    run = receiver(source)
    page_push = await run.webhook(delivery(event_payload("page_updated")))
    comment_push = await run.webhook(
        delivery(event_payload("comment_created", 1, comment={"id": 40001}), delivery_id="d-2")
    )
    assert page_push.events[0].item == pulled.upserts[0]
    assert comment_push.events[0].item == pulled.upserts[1]


@pytest.mark.parametrize("event", ["page_created", "page_updated", "page_restored"])
async def test_events_that_bring_content_back_read_it(event):
    source = confluence([page(1)])
    result = await receiver(source).webhook(delivery(event_payload(event)))
    assert [type(e) for e in result.events] == [ItemUpsert]
    assert source.requests[-1].url.path == "/wiki/rest/api/content/30001"


@pytest.mark.parametrize("event", ["page_removed", "page_trashed", "blog_removed", "blog_trashed"])
async def test_events_that_take_content_away_delete_it_without_reading(event):
    run = receiver(blog_posts=True)
    result = await run.webhook(delivery(event_payload(event)))
    assert result.events == (ItemDelete("30001"),)
    assert run.source.requests == []


async def test_a_page_that_cannot_be_read_any_more_is_deleted():
    source = MockSource()
    source.add("GET", f"{API}/content/30001", status=404)
    result = await receiver(source).webhook(delivery(event_payload("page_updated")))
    assert result.events == (ItemDelete("30001"),)


async def test_space_given_as_an_object_is_understood():
    payload = event_payload("page_created")
    payload["page"] = {"id": "30001", "space": {"key": "DOCS"}}
    result = await receiver(confluence([page(1)])).webhook(delivery(payload))
    assert len(result.events) == 1


async def test_events_of_other_spaces_are_dropped_without_reading():
    run = receiver()
    created = await run.webhook(delivery(event_payload("page_created", space="HR")))
    assert created.events == ()
    assert run.source.requests == []


async def test_an_update_naming_another_space_may_be_a_move_out_of_the_connection():
    result = await receiver().webhook(
        delivery(event_payload("page_updated", space="HR"), delivery_id="d-1")
    )
    assert result.events == (ItemDelete("30001"),)


async def test_a_page_that_moved_out_is_deleted_even_when_the_payload_hides_it():
    source = confluence([page(1, space="HR")])
    result = await receiver(source).webhook(delivery(event_payload("page_updated")))
    assert result.events == (ItemDelete("30001"),)


async def test_blog_posts_follow_their_setting():
    blog = page(5, kind="blogpost")
    off = await receiver().webhook(delivery(event_payload("blog_created", 5)))
    assert off.events == ()

    source = confluence([blog])
    on = await receiver(source, blog_posts=True).webhook(delivery(event_payload("blog_created", 5)))
    assert on.events[0].item.external_id == "30005"
    assert on.events[0].item.metadata["kind"] == "blogpost"


async def test_comment_events():
    remark = comment(1, on=1)
    source = confluence([page(1)])
    source.add("GET", f"{API}/content/40001", json=remark)
    run = receiver(source)

    created = await run.webhook(
        delivery(event_payload("comment_created", comment={"id": "40001"}), delivery_id="d-1")
    )
    assert created.events[0].item.external_id == "comment-40001"
    assert created.events[0].item.parent_external_id == "30001"

    removed = await run.webhook(
        delivery(event_payload("comment_removed", comment={"id": "40001"}), delivery_id="d-2")
    )
    assert removed.events == (ItemDelete("comment-40001"),)


async def test_comment_events_do_nothing_when_comments_are_left_out():
    run = receiver(comments=False)
    result = await run.webhook(delivery(event_payload("comment_created", comment={"id": "1"})))
    assert result.events == ()
    assert run.source.requests == []


async def test_a_comment_that_is_gone_is_deleted():
    source = MockSource()
    source.add("GET", f"{API}/content/40001", status=404)
    result = await receiver(source).webhook(
        delivery(event_payload("comment_updated", comment={"id": "40001"}))
    )
    assert result.events == (ItemDelete("comment-40001"),)


async def test_restricted_pages_follow_the_setting():
    hidden = page(2, read=restrictions(users=1))
    payload = event_payload("page_updated", 2)
    skipped = await receiver(confluence([hidden])).webhook(delivery(payload))
    assert skipped.events == (ItemDelete("30002"),)

    imported = await receiver(confluence([hidden]), restricted_content="import").webhook(
        delivery(payload, delivery_id="d-2")
    )
    assert imported.events[0].item.restricted is True


async def test_comments_of_restricted_pages_follow_the_setting():
    source = confluence([page(2, read=restrictions(users=1))])
    source.add("GET", f"{API}/content/40002", json=comment(2, on=2))
    payload = event_payload("comment_created", 2, comment={"id": "40002"})
    skipped = await receiver(source).webhook(delivery(payload))
    assert skipped.events == (ItemDelete("comment-40002"),)

    imported = await receiver(source, restricted_content="import").webhook(
        delivery(payload, delivery_id="d-2")
    )
    assert imported.events[0].item.restricted is True


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Hub-Signature": "sha256=" + "0" * 64},
        {"X-Hub-Signature": "not-a-signature"},
        {"X-Hub-Signature": "sha1=7d38cdd689735b008b3c702edd92eea23791c5f6"},
        {"X-Syna-Webhook-Secret": "guessed"},
        {"X-Syna-Webhook-Secret": ""},
    ],
)
async def test_bad_or_missing_authentication_is_rejected(headers):
    request = WebhookRequest(
        body=b'{"event": "page_removed", "page": {"id": 1}}',
        headers={"X-Atlassian-Webhook-Identifier": "d-1", **headers},
    )
    run = receiver()
    with pytest.raises(WebhookRejectedError) as raised:
        await run.webhook(request)
    assert raised.value.status_code == 401
    assert "webhook secret" in raised.value.message
    assert run.source.requests == []


async def test_signature_made_with_another_secret_is_rejected():
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(delivery(event_payload("page_removed"), secret="guessed"))


async def test_tampered_body_is_rejected():
    genuine = delivery(event_payload("page_removed"))
    forged = WebhookRequest(body=genuine.body.replace(b"30001", b"30009"), headers=genuine.headers)
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(forged)


async def test_the_secret_in_a_header_is_enough_for_senders_that_cannot_sign():
    request = webhook_request(
        event_payload("page_removed"),
        headers={"X-Syna-Webhook-Secret": SECRET, "X-Atlassian-Webhook-Identifier": "rule-1"},
    )
    result = await receiver().webhook(request)
    assert result.events == (ItemDelete("30001"),)
    assert result.delivery_id == "rule-1"


async def test_nothing_is_accepted_without_a_webhook_secret():
    run = ConnectorTester(
        ConfluenceConnector(),
        config=CONFIG,
        secrets={"email": SECRETS["email"], "api_token": SECRETS["api_token"]},
    )
    request = webhook_request(
        event_payload("page_removed"),
        headers={"X-Syna-Webhook-Secret": "", "X-Atlassian-Webhook-Identifier": "d-1"},
    )
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await run.webhook(request)


async def test_replayed_delivery_has_no_effect():
    run = receiver()
    request = delivery(event_payload("page_removed"), delivery_id="d-42")
    first = await run.webhook(request)
    second = await run.webhook(request)
    assert first.events == (ItemDelete("30001"),)
    assert second.events == ()
    assert second.delivery_id == "d-42"


async def test_delivery_without_identifier_falls_back_to_what_the_event_says():
    request = webhook_request(
        event_payload("page_removed"), headers={"X-Syna-Webhook-Secret": SECRET}
    )
    result = await receiver().webhook(request)
    assert result.delivery_id == "page_removed:30001:1772323200000"

    other = webhook_request(
        event_payload("page_removed", timestamp=1772323209000),
        headers={"X-Syna-Webhook-Secret": SECRET},
    )
    assert (await receiver().webhook(other)).delivery_id != result.delivery_id


async def test_delivery_that_cannot_be_told_from_a_replay_is_refused():
    payload = event_payload("page_removed")
    del payload["timestamp"]
    request = webhook_request(payload, headers={"X-Syna-Webhook-Secret": SECRET})
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400
    assert "replay" in raised.value.message


async def test_the_event_can_be_named_in_the_address():
    # An automation rule posts one event per rule: the name travels in the query.
    request = webhook_request(
        {"page": {"id": "30001"}},
        headers={"X-Syna-Webhook-Secret": SECRET, "X-Atlassian-Webhook-Identifier": "rule-1"},
        query={"event": "page_trashed"},
    )
    result = await receiver().webhook(request)
    assert result.events == (ItemDelete("30001"),)


async def test_unhandled_events_are_acknowledged_and_ignored():
    run = receiver()
    for number, event in enumerate(("page_viewed", "space_created", "comment_trashed", "")):
        request = delivery({"event": event, "page": {"id": 1}}, delivery_id=f"d-{number}")
        result = await run.webhook(request)
        assert result.events == ()
        assert result.delivery_id == f"d-{number}"
    assert run.source.requests == []


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"event": "page_created"}', b'{"event": "page_created", "page": {}}'],
)
async def test_payloads_that_are_not_confluence_events_are_rejected(body):
    request = webhook_request(
        body,
        headers={"X-Atlassian-Webhook-Identifier": "d-1"},
        secret=SECRET,
        signature_header="X-Hub-Signature",
        signature_prefix="sha256=",
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request)
    assert raised.value.status_code == 400
