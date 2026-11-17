import pytest
from syna_connector_sdk import UnsupportedOperationError, WebhookRejectedError, WebhookRequest
from transcripts_fakes import (
    GENERIC_CONFIG,
    GENERIC_SECRET,
    GENERIC_SECRETS,
    connect_with,
    generic_signed,
)

PAYLOAD = {
    "title": "Weekly sync",
    "started_at": "2026-03-05T16:00:00Z",
    "duration_seconds": 1800,
    "participants": ["Alice", {"name": "Bob"}, {"email": "carol@x.example"}, "Alice", ""],
    "url": "https://recordings.example/weekly",
    "summary": "We shipped it.",
    "action_items": ["Write the notes", {"text": "Send invoice", "assignee": "Bob", "done": True}],
    "segments": [
        {"speaker": "Alice", "start": 3, "text": "Hello."},
        {"speaker": "Alice", "start": "00:00:07", "text": "Welcome."},
        {"speaker": "Bob", "start": "1:02", "text": "Thanks."},
        {"speaker": "", "text": "  "},
    ],
}


def connect(**config):
    return connect_with(None, GENERIC_CONFIG, GENERIC_SECRETS, **config)


async def deliver(payload, **kwargs):
    return await connect().webhook(generic_signed(payload, **kwargs))


async def test_json_with_segments_becomes_a_speaker_labelled_meeting():
    result = await deliver(PAYLOAD)
    (upsert,) = result.events
    item = upsert.item
    assert item.type == "transcript"
    assert item.title == "Weekly sync"
    assert item.url == "https://recordings.example/weekly"
    assert item.created_at.isoformat() == "2026-03-05T16:00:00+00:00"
    assert item.body == (
        "Meeting on 2026-03-05 at 16:00 UTC, 30 minutes.\n\n"
        "Participants: Alice, Bob, carol@x.example.\n\n"
        "Recording: https://recordings.example/weekly\n\n"
        "## Summary\n\nWe shipped it.\n\n"
        "## Action items\n\n- [ ] Write the notes\n- [x] Send invoice (Bob)\n\n"
        "## Transcript\n\n"
        "**Alice** · 00:03\nHello. Welcome.\n\n"
        "**Bob** · 01:02\nThanks."
    )


async def test_a_webvtt_transcript_is_parsed_with_its_voice_tags():
    vtt = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<v Alice>Hello team.</v>\n\n"
        "00:00:04.000 --> 00:00:06.000\n<v Bob>Hi!</v>\n"
    )
    payload = {"title": "Standup", "started_at": "2026-03-05T09:00:00+01:00", "transcript": vtt}
    item = (await deliver(payload)).events[0].item
    assert item.body.endswith(
        "## Transcript\n\n**Alice** · 00:01\nHello team.\n\n**Bob** · 00:04\nHi!"
    )
    assert item.created_at.isoformat() == "2026-03-05T09:00:00+01:00"
    assert "08:00 UTC" in item.body


async def test_an_srt_transcript_is_parsed():
    srt = (
        "1\n00:00:01,000 --> 00:00:03,000\nAlice: Hello team.\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\nBob: Hi!\n"
    )
    item = (
        (
            await deliver(
                {"title": "Standup", "started_at": "2026-03-05T09:00:00Z", "transcript": srt}
            )
        )
        .events[0]
        .item
    )
    assert "**Alice** · 00:01\nHello team." in item.body
    assert "**Bob** · 00:04\nHi!" in item.body


async def test_a_plain_text_transcript_is_kept_as_it_came():
    payload = {
        "title": "Call",
        "started_at": "2026-03-05T09:00:00Z",
        "transcript": "Alice: hi\nBob: hello\n",
    }
    item = (await deliver(payload)).events[0].item
    assert item.body.endswith("## Transcript\n\nAlice: hi\nBob: hello")


async def test_segments_win_over_a_transcript_text():
    payload = {**PAYLOAD, "transcript": "ignored"}
    assert "ignored" not in (await deliver(payload)).events[0].item.body


async def test_the_identifier_is_given_or_derived_from_title_and_start():
    given = (await deliver({**PAYLOAD, "id": 4711})).events[0].item
    assert given.external_id == "4711"

    first = (await deliver(PAYLOAD)).events[0].item
    again = (await deliver({**PAYLOAD, "summary": "Edited summary"})).events[0].item
    assert first.external_id == again.external_id  # the same meeting sent again is updated
    assert first.external_id.startswith("sha256:")

    same_instant = {**PAYLOAD, "started_at": "2026-03-05T17:00:00+01:00"}
    assert (await deliver(same_instant)).events[0].item.external_id == first.external_id
    other_day = {**PAYLOAD, "started_at": "2026-03-12T16:00:00Z"}
    assert (await deliver(other_day)).events[0].item.external_id != first.external_id
    other_title = {**PAYLOAD, "title": "Another"}
    assert (await deliver(other_title)).events[0].item.external_id != first.external_id


async def test_an_identifier_makes_the_date_optional():
    item = (
        (await deliver({"id": "abc", "title": "Call", "segments": [{"text": "hi"}]})).events[0].item
    )
    assert item.created_at is None
    assert item.body == "## Transcript\n\nhi"


async def test_delivery_identifier_is_the_senders_or_the_fingerprint_of_the_body():
    run = connect()
    named = await run.webhook(generic_signed(PAYLOAD, delivery="evt-1"))
    assert named.delivery_id == "evt-1"
    anonymous = generic_signed(PAYLOAD)
    first = await run.webhook(anonymous)
    assert first.delivery_id.startswith("sha256:")
    again = await run.webhook(anonymous)
    assert again.events == ()
    assert run.replayed == [first.delivery_id]
    edited = await run.webhook(generic_signed({**PAYLOAD, "summary": "Edited"}))
    assert len(edited.events) == 1


async def test_bearer_authentication():
    run = connect(authentication="bearer")
    assert (await run.webhook(generic_signed(PAYLOAD, bearer=True))).events
    for secret in ("wrong-secret-of-enough-length", ""):
        with pytest.raises(WebhookRejectedError):
            await run.webhook(generic_signed(PAYLOAD, bearer=True, secret=secret))
    with pytest.raises(WebhookRejectedError):  # a signature is not accepted in this mode
        await run.webhook(generic_signed(PAYLOAD))


@pytest.mark.parametrize(
    "tamper",
    [
        lambda r: WebhookRequest(body=r.body, headers={}),
        lambda r: WebhookRequest(body=r.body.replace(b"Weekly", b"Daily"), headers=r.headers),
        lambda r: WebhookRequest(body=r.body, headers={"X-Syna-Signature": "0" * 64}),
        lambda r: WebhookRequest(
            body=r.body, headers={"Authorization": f"Bearer {GENERIC_SECRET}"}
        ),
    ],
    ids=["unsigned", "tampered-body", "wrong-signature", "bearer-in-signature-mode"],
)
async def test_unauthenticated_requests_are_rejected_before_the_content_is_read(tamper):
    with pytest.raises(WebhookRejectedError) as raised:
        await connect().webhook(tamper(generic_signed(PAYLOAD)))
    assert raised.value.status_code == 401


async def test_the_signature_may_carry_a_prefix():
    request = generic_signed(PAYLOAD)
    prefixed = WebhookRequest(
        body=request.body,
        headers={"X-Syna-Signature": "sha256=" + request.header("x-syna-signature")},
    )
    assert (await connect().webhook(prefixed)).events


async def test_a_short_or_missing_secret_accepts_nothing():
    for secrets in ({}, {"webhook_secret": "short"}):
        run = connect_with(None, GENERIC_CONFIG, secrets)
        with pytest.raises(WebhookRejectedError, match="no usable secret"):
            await run.webhook(generic_signed(PAYLOAD, secret=secrets.get("webhook_secret", "")))


async def test_large_requests_are_refused_by_size():
    run = connect(max_payload_bytes=100)
    with pytest.raises(WebhookRejectedError) as raised:
        await run.webhook(generic_signed(PAYLOAD))
    assert raised.value.status_code == 413
    assert "limit of 100 bytes" in raised.value.message


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([1], "must be a JSON object"),
        ({"started_at": "2026-03-05T16:00:00Z", "segments": []}, "needs a 'title'"),
        ({"title": "  ", "segments": []}, "needs a 'title'"),
        ({"title": "x", "segments": [{"text": "a"}]}, "needs a 'started_at'"),
        ({"title": "x", "started_at": "yesterday", "segments": []}, "not a date"),
        ({"title": "x", "started_at": 5, "segments": []}, "not a date"),
        ({"title": "x", "id": True, "segments": []}, "'id' must be"),
        ({"title": "x", "id": "a"}, "needs 'segments'"),
        ({"title": "x", "id": "a", "segments": "text"}, "list of {speaker"),
        ({"title": "x", "id": "a", "segments": ["text"]}, "Each segment"),
        ({"title": "x", "id": "a", "segments": [{"text": 5}]}, "Each segment"),
        (
            {"title": "x", "id": "a", "segments": [{"text": "a", "start": "soon"}]},
            "'start' must be",
        ),
        (
            {"title": "x", "id": "a", "segments": [{"text": "a"}], "duration_seconds": "long"},
            "number of seconds",
        ),
        (
            {"title": "x", "id": "a", "segments": [{"text": "a"}], "duration_seconds": -5},
            "number of seconds",
        ),
        (
            {"title": "x", "id": "a", "segments": [{"text": "a"}], "participants": "Alice"},
            "list of names",
        ),
        (
            {"title": "x", "id": "a", "segments": [{"text": "a"}], "action_items": "do it"},
            "must be a list",
        ),
        ({"title": "x", "id": "a", "segments": [{"text": "a"}], "summary": 5}, "must be text"),
    ],
)
async def test_authentic_but_unusable_payloads_say_what_to_change(payload, message):
    with pytest.raises(WebhookRejectedError, match=message) as raised:
        await deliver(payload)
    assert raised.value.status_code == 422
    assert raised.value.fix


async def test_a_body_that_is_not_json_is_refused_after_authentication():
    with pytest.raises(WebhookRejectedError) as raised:
        await connect().webhook(generic_signed(b"{not json"))
    assert raised.value.status_code == 400


async def test_links_that_are_not_web_addresses_are_dropped():
    item = (await deliver({**PAYLOAD, "url": "javascript:alert(1)"})).events[0].item
    assert item.url is None
    assert "Recording" not in item.body


async def test_there_is_nothing_to_synchronize():
    # A full sync would remove every transcript that was sent, so it is refused.
    with pytest.raises(UnsupportedOperationError, match="nothing to synchronize"):
        await connect().pull()
