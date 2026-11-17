import time

import httpx
import pytest
from syna_connector_sdk import (
    AuthenticationError,
    ItemUpsert,
    RateLimitedError,
    TransientError,
    WebhookRejectedError,
    WebhookRequest,
)
from transcripts_fakes import (
    FATHOM,
    FATHOM_CONFIG,
    FATHOM_SECRETS,
    Fathom,
    connect_with,
    fathom_meeting,
    fathom_signed,
)


def connect(fathom: Fathom, **config):
    return connect_with(fathom.source, FATHOM_CONFIG, FATHOM_SECRETS, **config)


async def test_a_meeting_becomes_an_item_with_everything_the_api_gives():
    fathom = Fathom([fathom_meeting(1)])
    result = await connect(fathom).pull()
    (item,) = result.upserts
    assert item.external_id == "1001"
    assert item.type == "transcript"
    assert item.title == "Meeting 1"
    assert item.url == "https://fathom.video/calls/1001"  # not the public share link
    assert item.author.name == "Alice Johnson"
    assert item.created_at.isoformat() == "2026-03-05T16:00:00+00:00"
    assert item.metadata["duration_seconds"] == 2700
    assert item.metadata["participants"] == ["Alice Johnson", "bob@partner.example", "Bob"]
    assert item.body == (
        "Meeting on 2026-03-05 at 16:00 UTC, 45 minutes.\n\n"
        "Participants: Alice Johnson, bob@partner.example, Bob.\n\n"
        "Recording: https://fathom.video/calls/1001\n\n"
        "## Summary\n\n#### Summary\nBudget.\n\n"
        "## Action items\n\n- [ ] Email revised proposal (Alice Johnson)\n- [x] Book the room\n\n"
        "## Transcript\n\n"
        "**Alice Johnson** · 00:05\nLet's revisit the budget. Starting with Q1.\n\n"
        "**Bob** · 1:02:03\nSounds good."
    )


async def test_the_request_asks_for_everything_in_one_go_with_the_key():
    fathom = Fathom([fathom_meeting(1)])
    run = connect(fathom)
    result = await run.pull()
    request = fathom.source.requests[0]
    assert request.headers["X-Api-Key"] == FATHOM_SECRETS["api_key"]
    assert fathom.calls()[0]["include_transcript"] == "true"
    assert fathom.calls()[0]["include_summary"] == "true"
    assert fathom.calls()[0]["include_action_items"] == "true"
    run.assert_no_secret_leaked(result)


async def test_pages_are_followed_and_the_position_is_saved_after_each_stretch():
    fathom = Fathom([fathom_meeting(n, f"2026-0{1 + n % 3}-1{n}T10:00:00Z") for n in range(1, 6)])
    result = await connect(fathom, start_date="2025-06-01").pull()
    assert len(result.upserts) == 5
    assert sorted(i.external_id for i in result.upserts) == ["1001", "1002", "1003", "1004", "1005"]
    # 2025-06-01 to 2026-03-15 is four stretches of at most ninety days.
    assert len(result.checkpoints) == 4
    assert result.cursor == {"until": "2026-03-15T12:00:00+00:00"}
    assert any("cursor" in call for call in fathom.calls())


async def test_a_stretch_is_asked_with_a_second_of_margin():
    fathom = Fathom()
    await connect(fathom).pull()
    assert fathom.calls()[0]["created_after"] == "2025-12-31T23:59:59Z"
    assert fathom.calls()[0]["created_before"] == "2026-03-15T12:00:00Z"


async def test_the_first_sync_starts_at_the_chosen_date_or_at_the_beginning():
    chosen = Fathom()
    await connect(chosen, start_date="2026-02-01").pull()
    assert chosen.calls()[0]["created_after"] == "2026-01-31T23:59:59Z"
    unbounded = Fathom()
    await connect(unbounded, start_date=None).pull()
    assert unbounded.calls()[0]["created_after"] == "2015-12-31T23:59:59Z"


async def test_next_sync_reads_again_three_days_for_transcripts_that_were_not_ready():
    fathom = Fathom([fathom_meeting(1, "2026-03-10T10:00:00Z", transcript=None)])
    first = await connect(fathom).pull()
    assert first.upserts == []  # no transcript yet: nothing worth keeping
    fathom.meetings[0]["transcript"] = fathom_meeting(1)["transcript"]
    fathom.meetings.append(fathom_meeting(2, "2026-03-14T10:00:00Z"))
    second = await connect(fathom).pull(first.cursor)
    assert fathom.calls()[-1]["created_after"] == "2026-03-12T11:59:59Z"
    assert [i.external_id for i in second.upserts] == ["1002"]  # the first one is older than that

    inside = Fathom([fathom_meeting(3, "2026-03-13T10:00:00Z")])
    third = await connect(inside).pull(first.cursor)
    assert [i.external_id for i in third.upserts] == ["1003"]


async def test_a_meeting_the_api_gives_in_an_unknown_form_does_not_stop_the_others():
    fathom = Fathom(
        [
            {"recording_id": 7, "created_at": "2026-03-05T16:00:00Z", "transcript": ["oops"]},
            fathom_meeting(2),
        ]
    )
    run = connect(fathom)
    result = await run.pull()
    assert [i.external_id for i in result.upserts] == ["1002"]
    assert any("skipped" in line for line in run.logs)


async def test_the_api_key_is_required_and_a_wrong_one_is_explained():
    with pytest.raises(Exception, match="API key"):
        await connect_with(Fathom().source, FATHOM_CONFIG, {}).pull()

    fathom = Fathom()
    fathom.source.add("GET", FATHOM, status=401)
    # The mocked route answers with its handler first, then 401 for the following requests.
    run = connect(fathom)
    await run.pull()
    with pytest.raises(AuthenticationError) as raised:
        await run.pull()
    assert raised.value.message == "Fathom rejected the API key: it is wrong or it was revoked."
    assert "Settings, API Access" in raised.value.fix


async def test_rate_limits_and_outages():
    fathom = Fathom([fathom_meeting(1)])
    fathom.source._routes[0].handler = lambda request: httpx.Response(
        429, headers={"Retry-After": "120"}
    )
    result = await connect(fathom).pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 120

    down = Fathom()
    down.source._routes[0].handler = lambda request: httpx.Response(503)
    with pytest.raises(TransientError):
        await connect(down).pull()


def webhook(meeting=None, **kwargs):
    return fathom_signed(meeting or fathom_meeting(1), **kwargs)


async def test_webhook_delivers_the_meeting_without_any_request():
    fathom = Fathom()
    run = connect(fathom)
    result = await run.webhook(webhook(delivery="msg_42"))
    assert result.delivery_id == "msg_42"
    (upsert,) = result.events
    assert isinstance(upsert, ItemUpsert)
    assert upsert.item.external_id == "1001"
    assert fathom.source.requests == []
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_a_meeting_identically():
    fathom = Fathom([fathom_meeting(1)])
    pulled = await connect(fathom).pull()
    pushed = await connect(fathom).webhook(webhook())
    assert pushed.events[0].item == pulled.upserts[0]


async def test_a_webhook_without_transcript_waits_for_the_next_sync():
    result = await connect(Fathom()).webhook(webhook(fathom_meeting(1, transcript=None)))
    assert result.events == ()
    assert result.delivery_id == "msg_001"


async def test_signature_accepts_any_of_several_listed_signatures():
    request = webhook(extra=["v1,AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "v2,whatever"])
    assert (await connect(Fathom()).webhook(request)).events


@pytest.mark.parametrize(
    "tamper",
    [
        lambda r: WebhookRequest(body=r.body, headers={}),
        lambda r: WebhookRequest(
            body=r.body.replace(b"Meeting 1", b"Meeting X"), headers=r.headers
        ),
        lambda r: WebhookRequest(
            body=r.body, headers={**r.headers, "webhook-signature": "v1,AAAA"}
        ),
        lambda r: WebhookRequest(body=r.body, headers={**r.headers, "webhook-signature": ""}),
        lambda r: WebhookRequest(body=r.body, headers={**r.headers, "webhook-id": "msg_other"}),
        lambda r: WebhookRequest(body=r.body, headers={**r.headers, "webhook-timestamp": "abc"}),
        lambda r: WebhookRequest(body=r.body, headers={**r.headers, "webhook-timestamp": "\u00b2"}),
    ],
    ids=[
        "unsigned",
        "tampered-body",
        "wrong-signature",
        "empty",
        "other-id",
        "bad-timestamp",
        "other-digits",
    ],
)
async def test_bad_or_missing_signatures_are_rejected(tamper):
    with pytest.raises(WebhookRejectedError) as raised:
        await connect(Fathom()).webhook(tamper(webhook()))
    assert raised.value.status_code in (400, 401)


async def test_a_signature_made_with_another_secret_is_rejected():
    with pytest.raises(WebhookRejectedError, match="does not match"):
        await connect(Fathom()).webhook(webhook(key=b"another key of thirty-two bytes!!!"))


@pytest.mark.parametrize("offset", [-301, 301, -86400])
async def test_old_or_future_requests_are_rejected_even_when_signed(offset):
    request = webhook(timestamp=int(time.time()) + offset)
    with pytest.raises(WebhookRejectedError, match="five minutes"):
        await connect(Fathom()).webhook(request)


async def test_the_timestamp_is_part_of_what_is_signed():
    genuine = webhook(timestamp=int(time.time()) - 1000)
    refreshed = WebhookRequest(
        body=genuine.body, headers={**genuine.headers, "webhook-timestamp": str(int(time.time()))}
    )
    with pytest.raises(WebhookRejectedError, match="does not match"):
        await connect(Fathom()).webhook(refreshed)


async def test_nothing_is_accepted_without_a_webhook_secret():
    run = connect_with(Fathom().source, FATHOM_CONFIG, {"api_key": FATHOM_SECRETS["api_key"]})
    with pytest.raises(WebhookRejectedError, match="no webhook secret"):
        await run.webhook(webhook())


async def test_a_secret_that_is_not_a_fathom_secret_is_explained():
    run = connect_with(Fathom().source, FATHOM_CONFIG, {"webhook_secret": "not base64 !!"})
    with pytest.raises(WebhookRejectedError, match="not a Fathom secret"):
        await run.webhook(webhook())


async def test_replayed_delivery_has_no_effect():
    run = connect(Fathom())
    request = webhook(delivery="msg_9")
    assert (await run.webhook(request)).events
    again = await run.webhook(request)
    assert again.events == ()
    assert run.replayed == ["msg_9"]


@pytest.mark.parametrize("body", [b"not json", b"[1]", b'{"recording_id": 1, "transcript": [{}]}'])
async def test_authentic_but_malformed_requests_are_refused(body):
    with pytest.raises(WebhookRejectedError) as raised:
        await connect(Fathom()).webhook(fathom_signed(body))
    assert raised.value.status_code == 400
