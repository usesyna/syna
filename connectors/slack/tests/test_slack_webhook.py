import time

import pytest
from slack_fakes import (
    GENERAL,
    SECRETS,
    Slack,
    at,
    event,
    new_message,
    signed,
)
from syna_connector_sdk import (
    ItemDelete,
    ItemUpsert,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResponse,
    hmac_sha256,
)
from syna_connector_sdk.testing import ConnectorTester
from syna_connector_slack import SlackConnector, url_verification_challenge

DAY = f"{GENERAL}:day:2026-03-10"


def workspace() -> Slack:
    slack = Slack()
    slack.post(at("2026-03-10", "09:00"), "first message")
    return slack


def item_of(result):
    (upsert, *_) = result.events
    assert isinstance(upsert, ItemUpsert)
    return upsert.item


async def test_new_message_rebuilds_the_day_it_belongs_to():
    slack = workspace()
    slack.post(at("2026-03-10", "09:30"), "second <@U2>")
    run = slack.tester()
    result = await run.webhook(signed(event(new_message(at("2026-03-10", "09:30")), "Ev42")))

    assert result.delivery_id == "Ev42"
    (upsert,) = result.events
    assert upsert.item.external_id == DAY
    assert "first message" in upsert.item.body
    assert "second @Grace H" in upsert.item.body
    # The payload only gives coordinates: everything is read from the API.
    assert len(slack.calls("conversations.history")) == 1
    assert slack.calls("conversations.history")[0]["oldest"] == at("2026-03-10", "00:00", 0)
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_a_day_identically():
    slack = workspace()
    slack.post(at("2026-03-10", "09:30"), "second", files=[{"name": "a.txt"}])
    pulled = await slack.tester().pull()
    pushed = await slack.tester().webhook(signed(event(new_message(at("2026-03-10", "09:30")))))
    assert pushed.events[0].item == pulled.upserts[0]


async def test_webhook_and_pull_describe_a_thread_identically():
    slack = workspace()
    root = slack.find(at("2026-03-10", "09:00"))
    slack.reply(root["ts"], at("2026-03-10", "09:10"), "a reply")
    pulled = await slack.tester().pull()
    thread = next(i for i in pulled.upserts if i.metadata["kind"] == "thread")
    reply = new_message(at("2026-03-10", "09:10"), thread_ts=root["ts"])
    pushed = await slack.tester().webhook(signed(event(reply)))
    assert pushed.events[0] == ItemUpsert(thread)


async def test_first_reply_makes_a_thread_and_takes_the_message_out_of_its_day():
    slack = workspace()
    slack.post(at("2026-03-10", "09:05"), "unrelated")
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "the reply")
    reply = new_message(at("2026-03-10", "09:10"), thread_ts=root)
    result = await slack.tester().webhook(signed(event(reply)))

    thread, day = (e.item for e in result.events)
    assert thread.external_id == f"{GENERAL}:thread:{root}"
    assert "the reply" in thread.body
    assert day.external_id == DAY
    assert "first message" not in day.body
    assert "unrelated" in day.body


async def test_another_reply_only_updates_the_thread():
    slack = workspace()
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "one")
    slack.reply(root, at("2026-03-10", "09:20"), "two")
    reply = new_message(at("2026-03-10", "09:20"), thread_ts=root)
    result = await slack.tester().webhook(signed(event(reply)))
    assert [e.item.external_id for e in result.events] == [f"{GENERAL}:thread:{root}"]
    assert slack.calls("conversations.history") == []


async def test_broadcast_reply_updates_the_thread():
    slack = workspace()
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "also here", subtype="thread_broadcast")
    reply = new_message(at("2026-03-10", "09:10"), thread_ts=root, subtype="thread_broadcast")
    result = await slack.tester().webhook(signed(event(reply)))
    thread, day = result.events
    assert thread.item.external_id == f"{GENERAL}:thread:{root}"
    # Its day has nothing else: the first message moved to the thread.
    assert day == ItemDelete(DAY)


async def test_an_edited_message_updates_its_day():
    slack = workspace()
    slack.edit(at("2026-03-10", "09:00"), "first message, edited")
    changed = {
        "type": "message",
        "subtype": "message_changed",
        "channel": GENERAL,
        "channel_type": "channel",
        "message": {
            "type": "message",
            "user": "U1",
            "text": "first message, edited",
            "ts": at("2026-03-10", "09:00"),
        },
        "previous_message": {"text": "first message", "ts": at("2026-03-10", "09:00")},
        "ts": at("2026-03-10", "10:00"),
    }
    result = await slack.tester().webhook(signed(event(changed)))
    assert "first message, edited" in item_of(result).body


async def test_an_edited_reply_updates_its_thread():
    slack = workspace()
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "typo")
    slack.edit(at("2026-03-10", "09:10"), "fixed")
    changed = {
        "type": "message",
        "subtype": "message_changed",
        "channel": GENERAL,
        "channel_type": "channel",
        "message": {"text": "fixed", "ts": at("2026-03-10", "09:10"), "thread_ts": root},
        "ts": at("2026-03-10", "10:00"),
    }
    result = await slack.tester().webhook(signed(event(changed)))
    item = item_of(result)
    assert item.external_id == f"{GENERAL}:thread:{root}"
    assert "fixed" in item.body
    assert "typo" not in item.body


def deleted(ts: str, **previous) -> dict:
    return {
        "type": "message",
        "subtype": "message_deleted",
        "channel": GENERAL,
        "channel_type": "channel",
        "deleted_ts": ts,
        "previous_message": {"ts": ts, **previous},
        "ts": at("2026-03-10", "12:00"),
    }


async def test_a_deleted_message_leaves_its_day():
    slack = workspace()
    slack.post(at("2026-03-10", "09:30"), "oops")
    slack.delete(at("2026-03-10", "09:30"))
    result = await slack.tester().webhook(signed(event(deleted(at("2026-03-10", "09:30")))))
    item = item_of(result)
    assert "first message" in item.body
    assert "oops" not in item.body


async def test_a_day_left_empty_is_deleted_by_the_webhook():
    slack = workspace()
    slack.delete(at("2026-03-10", "09:00"))
    result = await slack.tester().webhook(signed(event(deleted(at("2026-03-10", "09:00")))))
    assert result.events == (ItemDelete(DAY),)


async def test_deleting_the_last_reply_turns_the_thread_back_into_a_message():
    slack = workspace()
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "only reply")
    slack.delete(at("2026-03-10", "09:10"))
    gone = deleted(at("2026-03-10", "09:10"), thread_ts=root)
    result = await slack.tester().webhook(signed(event(gone)))
    assert result.events[0] == ItemDelete(f"{GENERAL}:thread:{root}")
    day = result.events[1].item
    assert day.external_id == DAY
    assert "first message" in day.body


async def test_deleting_a_reply_keeps_the_rest_of_the_thread():
    slack = workspace()
    root = at("2026-03-10", "09:00")
    slack.reply(root, at("2026-03-10", "09:10"), "stays")
    slack.reply(root, at("2026-03-10", "09:11"), "goes")
    slack.delete(at("2026-03-10", "09:11"))
    gone = deleted(at("2026-03-10", "09:11"), thread_ts=root)
    result = await slack.tester().webhook(signed(event(gone)))
    upsert = result.events[0]
    assert "stays" in upsert.item.body
    assert "goes" not in upsert.item.body


async def test_a_thread_that_no_longer_exists_is_deleted():
    slack = workspace()
    root = at("2026-03-09", "09:00")
    gone = deleted(root, thread_ts=root)
    result = await slack.tester().webhook(signed(event(gone)))
    assert result.events == (ItemDelete(f"{GENERAL}:thread:{root}"),)


async def test_a_busy_day_is_left_to_the_next_sync():
    slack = workspace()
    for minute in range(1100):
        slack.post(at("2026-03-10", "10:00", minute), f"burst {minute}")
    run = slack.tester()
    result = await run.webhook(signed(event(new_message(at("2026-03-10", "10:00", 5)))))
    assert result.events == ()
    assert len(slack.calls("conversations.history")) == 5
    assert any("left to the next sync" in line for line in run.logs)


@pytest.mark.parametrize(
    "inner",
    [
        new_message(at("2026-03-10", "09:00"), channel="D0DIRECT1", channel_type="im"),
        new_message(at("2026-03-10", "09:00"), channel="G0GROUPDM", channel_type="mpim"),
        new_message(at("2026-03-10", "09:00"), channel="C0OTHER01"),
        {"type": "message", "subtype": "channel_join", "channel": GENERAL, "ts": "1.0"},
        {"type": "message", "subtype": "channel_name", "channel": GENERAL, "ts": "1.0"},
        {"type": "channel_rename", "channel": {"id": GENERAL, "name": "company"}},
        {"type": "channel_archive", "channel": GENERAL, "user": "U1"},
        {"type": "reaction_added", "reaction": "tada"},
        {"type": "channel_deleted", "channel": "C0OTHER01"},
    ],
    ids=[
        "direct-message",
        "group-direct-message",
        "channel-not-imported",
        "join",
        "rename-message",
        "rename",
        "archive",
        "other-event",
        "other-channel-deleted",
    ],
)
async def test_events_that_change_nothing_are_acknowledged_without_requests(inner):
    slack = workspace()
    run = slack.tester()
    result = await run.webhook(signed(event(inner, "Ev77")))
    assert result.events == ()
    assert result.delivery_id == "Ev77"
    assert slack.source.requests == []


async def test_a_deleted_channel_takes_its_content_with_it():
    result = (
        await workspace()
        .tester()
        .webhook(signed(event({"type": "channel_deleted", "channel": GENERAL})))
    )
    assert result.events == (ItemDelete(GENERAL),)


async def test_a_channel_the_bot_can_no_longer_see_is_ignored():
    slack = workspace()
    slack.channels[GENERAL]["is_member"] = False
    run = slack.tester()
    result = await run.webhook(signed(event(new_message(at("2026-03-10", "09:00")))))
    assert result.events == ()
    assert any("not a member" in line for line in run.logs)


async def test_url_verification_is_accepted_when_signed_and_exposes_its_challenge():
    request = signed({"type": "url_verification", "challenge": "3eZbrw1aBm2rZgRN", "token": "x"})
    result = await workspace().tester().webhook(request)
    assert result.events == ()
    assert result.delivery_id is None
    assert url_verification_challenge(request) == "3eZbrw1aBm2rZgRN"
    assert url_verification_challenge(signed(event(new_message("1.0")))) is None
    assert url_verification_challenge(WebhookRequest(body=b"not json")) is None


async def test_a_signed_url_verification_is_answered_with_its_challenge():
    request = signed({"type": "url_verification", "challenge": "3eZbrw1aBm2rZgRN", "token": "x"})
    result = await workspace().tester().webhook(request)
    assert result.response == WebhookResponse(body="3eZbrw1aBm2rZgRN", content_type="text/plain")


async def test_url_verification_is_not_answered_without_a_valid_signature():
    forged = signed({"type": "url_verification", "challenge": "abc"}, secret="guessed")
    with pytest.raises(WebhookRejectedError):
        await workspace().tester().webhook(forged)


def test_signature_follows_the_slack_example():
    # The worked example of the Slack documentation .
    from syna_connector_slack.webhook import verify

    body = (
        b"token=xyzz0WbapA4vBCDEFasx0q6G&team_id=T1DC2JH3J&team_domain=testteamnow&channel_id=G8PSS9T3V"
        b"&channel_name=foobar&user_id=U2CERLKJA&user_name=roadrunner&command=%2Fwebhook-collect"
        b"&text=&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2FT1DC2JH3J%2F397700885554"
        b"%2F96rGlfmibIGlgcZRskXaIFfN&trigger_id=398738663015.47445629121.803a0bc887a14d10d2c447fce8b6703c"
    )
    request = WebhookRequest(
        body=body,
        headers={
            "X-Slack-Request-Timestamp": "1531420618",
            "X-Slack-Signature": (
                "v0=a2114d57b48eac39b9ad189dd8316235a7b4a8d21a10bd27519666489c69b503"
            ),
        },
    )
    verify(request, "8f742231b10e8888abcd99yyyzzz85a5", now=1531420618)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda r: WebhookRequest(body=r.body, headers={}),
        lambda r: WebhookRequest(body=r.body.replace(b"hello", b"HELLO"), headers=r.headers),
        lambda r: WebhookRequest(
            body=r.body, headers={**r.headers, "X-Slack-Signature": "v0=" + "0" * 64}
        ),
        lambda r: WebhookRequest(
            body=r.body, headers={**r.headers, "X-Slack-Signature": "v1=" + "0" * 64}
        ),
        lambda r: WebhookRequest(
            body=r.body,
            headers={**r.headers, "X-Slack-Signature": r.headers["x-slack-signature"][3:]},
        ),
    ],
    ids=["unsigned", "tampered-body", "wrong-signature", "wrong-version", "no-version"],
)
async def test_bad_or_missing_signatures_are_rejected_before_anything_is_read(tamper):
    slack = workspace()
    request = tamper(signed(event(new_message(at("2026-03-10", "09:00"), "hello"))))
    with pytest.raises(WebhookRejectedError) as raised:
        await slack.tester().webhook(request)
    assert raised.value.status_code in (400, 401)
    assert slack.source.requests == []


async def test_signature_made_with_another_secret_is_rejected():
    request = signed(event(new_message("1.0")), secret="another-secret-value")
    with pytest.raises(WebhookRejectedError, match="does not match"):
        await workspace().tester().webhook(request)


@pytest.mark.parametrize("offset", [-301, -3600, 301])
async def test_old_or_future_timestamps_are_rejected_even_when_signed(offset):
    request = signed(event(new_message("1.0")), timestamp=int(time.time()) + offset)
    with pytest.raises(WebhookRejectedError, match="five minutes") as raised:
        await workspace().tester().webhook(request)
    assert raised.value.status_code == 401


async def test_a_request_just_inside_the_five_minutes_is_accepted():
    request = signed(
        event(new_message(at("2026-03-10", "09:00"))), timestamp=int(time.time()) - 290
    )
    result = await workspace().tester().webhook(request)
    assert result.events


async def test_the_timestamp_is_part_of_what_is_signed():
    genuine = signed(
        event(new_message(at("2026-03-10", "09:00"))), timestamp=int(time.time()) - 400
    )
    refreshed = WebhookRequest(
        body=genuine.body,
        headers={**genuine.headers, "X-Slack-Request-Timestamp": str(int(time.time()))},
    )
    with pytest.raises(WebhookRejectedError, match="does not match"):
        await workspace().tester().webhook(refreshed)


@pytest.mark.parametrize("stamp", ["yesterday", "\u00b2", "\u0663"])
async def test_a_timestamp_that_is_not_a_number_is_rejected(stamp):
    genuine = signed(event(new_message("1.0")))
    request = WebhookRequest(
        body=genuine.body, headers={**genuine.headers, "X-Slack-Request-Timestamp": stamp}
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await workspace().tester().webhook(request)
    assert raised.value.status_code == 400


async def test_nothing_is_accepted_without_a_signing_secret():
    run = ConnectorTester(SlackConnector(), config={}, secrets={"bot_token": SECRETS["bot_token"]})
    with pytest.raises(WebhookRejectedError, match="no signing secret"):
        await run.webhook(signed(event(new_message("1.0")), secret=""))


async def test_a_replayed_delivery_has_no_effect():
    slack = workspace()
    run = slack.tester()
    request = signed(event(new_message(at("2026-03-10", "09:00")), "Ev9"))
    first = await run.webhook(request)
    again = await run.webhook(request)
    assert len(first.events) == 1
    assert again.events == ()
    assert again.delivery_id == "Ev9"
    assert run.replayed == ["Ev9"]
    other = await run.webhook(signed(event(new_message(at("2026-03-10", "09:00")), "Ev10")))
    assert len(other.events) == 1


async def test_slack_retries_carry_the_same_event_id():
    slack = workspace()
    run = slack.tester()
    first = signed(event(new_message(at("2026-03-10", "09:00")), "Ev11"))
    retry = signed(
        event(new_message(at("2026-03-10", "09:00")), "Ev11"),
        headers={"X-Slack-Retry-Num": "1", "X-Slack-Retry-Reason": "http_timeout"},
    )
    assert (await run.webhook(first)).events
    assert (await run.webhook(retry)).events == ()


@pytest.mark.parametrize(
    "payload",
    [
        [1, 2],
        {"type": "event_callback", "event": {"type": "message"}},
        {"type": "event_callback", "event_id": "Ev1"},
        {"type": "event_callback", "event_id": "Ev1", "event": "text"},
        {
            "type": "event_callback",
            "event_id": "Ev1",
            "event": {"type": "message", "channel": GENERAL},
        },
    ],
)
async def test_authentic_but_malformed_requests_are_refused(payload):
    with pytest.raises(WebhookRejectedError) as raised:
        await workspace().tester().webhook(signed(payload))
    assert raised.value.status_code == 400


async def test_a_body_that_is_not_json_is_refused_after_authentication():
    body = b"{not json"
    stamp = str(int(time.time()))
    signature = "v0=" + hmac_sha256(SECRETS["signing_secret"], f"v0:{stamp}:".encode() + body)
    request = WebhookRequest(
        body=body,
        headers={"X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": signature},
    )
    with pytest.raises(WebhookRejectedError) as raised:
        await workspace().tester().webhook(request)
    assert raised.value.status_code == 400


async def test_notices_that_are_not_events_are_acknowledged():
    request = signed({"type": "app_rate_limited", "minute_rate_limited": 1773446400})
    result = await workspace().tester().webhook(request)
    assert result.events == ()
    assert result.delivery_id is None
