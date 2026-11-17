import httpx
import pytest
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
    WebhookRejectedError,
    WebhookRequest,
)
from transcripts_fakes import (
    FIREFLIES_CONFIG,
    FIREFLIES_SECRET,
    FIREFLIES_SECRETS,
    Fireflies,
    connect_with,
    fireflies_signed,
    fireflies_transcript,
)


def connect(service: Fireflies, **config):
    return connect_with(service.source, FIREFLIES_CONFIG, FIREFLIES_SECRETS, **config)


def event(meeting="ff1", name="meeting.transcribed", **more):
    return {"event": name, "timestamp": 1772726400000, "meeting_id": meeting, **more}


async def test_a_transcript_becomes_an_item_with_everything_the_api_gives():
    service = Fireflies([fireflies_transcript(1)])
    result = await connect(service).pull()
    (item,) = result.upserts
    assert item.external_id == "ff1"
    assert item.type == "transcript"
    assert item.title == "Planning 1"
    assert item.url == "https://app.fireflies.ai/view/ff1"
    assert item.author.name == "alice@acme.example"
    assert item.created_at.isoformat() == "2026-03-05T16:00:00+00:00"
    assert item.metadata["duration_seconds"] == 2550  # 42.5 minutes
    assert item.metadata["participants"] == [
        "Alice",
        "Bob",
        "alice@acme.example",
        "bob@partner.example",
    ]
    assert item.body == (
        "Meeting on 2026-03-05 at 16:00 UTC, 43 minutes.\n\n"
        "Participants: Alice, Bob, alice@acme.example, bob@partner.example.\n\n"
        "Recording: https://app.fireflies.ai/view/ff1\n\n"
        "## Summary\n\nPlans for the quarter.\n\n"
        "## Action items\n\n"
        "- [ ] Send the plan (00:12) (Alice)\n- [ ] Review it (Bob)\n\n"
        "## Transcript\n\n"
        "**Alice** · 00:01\nWelcome all. First topic.\n\n"
        "**Bob** · 1:02:05\nReady."
    )


async def test_the_query_goes_out_with_the_key_and_the_stretch_to_read():
    service = Fireflies([fireflies_transcript(1)])
    run = connect(service)
    result = await run.pull()
    request = service.source.requests[0]
    assert request.headers["Authorization"] == f"Bearer {FIREFLIES_SECRETS['api_key']}"
    sent = service.queries()[0]
    assert "transcripts(fromDate: $from, toDate: $to, limit: $limit, skip: $skip)" in sent["query"]
    assert sent["variables"] == {
        "from": "2026-01-01T00:00:00Z",
        "to": "2026-03-15T12:00:00Z",
        "limit": 50,
        "skip": 0,
    }
    run.assert_no_secret_leaked(result)


async def test_pages_of_fifty_are_followed_and_the_position_is_saved_per_stretch():
    transcripts = [
        fireflies_transcript(n, f"2026-02-{1 + n % 27:02d}T10:00:00.000Z") for n in range(1, 121)
    ]
    service = Fireflies(transcripts)
    result = await connect(service, start_date="2025-06-01").pull()
    assert len(result.upserts) == 120
    assert sorted(q["variables"]["skip"] for q in service.queries()) == [0, 0, 0, 0, 50, 100]
    assert len(result.checkpoints) == 4
    assert result.cursor == {"until": "2026-03-15T12:00:00+00:00"}


async def test_next_sync_reads_again_three_days():
    service = Fireflies([fireflies_transcript(1, "2026-03-13T10:00:00.000Z")])
    first = await connect(service).pull()
    service.queries().clear()
    await connect(service).pull(first.cursor)
    assert service.queries()[-1]["variables"]["from"] == "2026-03-12T12:00:00Z"


async def test_a_transcript_that_is_not_ready_is_left_for_a_later_sync():
    service = Fireflies([fireflies_transcript(1, sentences=[])])
    assert (await connect(service).pull()).upserts == []


async def test_the_date_may_come_as_a_number_of_milliseconds():
    service = Fireflies([fireflies_transcript(1, dateString=None)])
    # The fake filters by dateString, so read the record through the parser directly.
    from syna_connector_transcripts.fireflies import parse_transcript

    meeting = parse_transcript(fireflies_transcript(1, dateString=None))
    assert meeting.started_at.isoformat() == "2026-03-05T16:00:00+00:00"
    assert parse_transcript(
        fireflies_transcript(1, dateString=None, date=1772726400)
    ).started_at == (meeting.started_at)
    assert service.source.requests == []


async def test_graphql_errors_are_explained():
    cases = [
        ({"code": "auth_failed", "message": "bad"}, AuthenticationError, "rejected the API key"),
        ({"code": "forbidden", "message": "Not for you."}, PermissionLostError, "Not for you"),
        ({"code": "account_cancelled", "message": "Cancelled"}, PermissionLostError, "Cancelled"),
        ({"code": "too_many_requests", "message": "Slow"}, RateLimitedError, ""),
        ({"code": "invalid_arguments", "message": "Bad date"}, ConnectorError, "Bad date"),
    ]
    for error, kind, text in cases:
        service = Fireflies()
        service.errors.append(error)
        with pytest.raises(kind) as raised:
            await connect(service).pull()
        assert text in raised.value.message


async def test_http_401_and_rate_limit_headers_are_handled_by_status():
    service = Fireflies()
    service.source._routes[0].handler = lambda request: httpx.Response(401)
    with pytest.raises(AuthenticationError, match="Fireflies rejected the API key"):
        await connect(service).pull()

    limited = Fireflies()
    limited.source._routes[0].handler = lambda request: httpx.Response(
        429, headers={"Retry-After": "90"}
    )
    result = await connect(limited).pull(raise_errors=False)
    assert isinstance(result.error, RateLimitedError)
    assert result.error.retry_after == 90


async def test_outages_are_retried_and_an_unreadable_answer_is_temporary():
    down = Fireflies()
    down.source._routes[0].handler = lambda request: httpx.Response(503)
    run = connect(down)
    with pytest.raises(TransientError):
        await run.pull()
    assert len(run.sleeps) == 3  # a query only reads: it is sent again before giving up

    garbled = Fireflies()
    garbled.source._routes[0].handler = lambda request: httpx.Response(200, text="<html>")
    with pytest.raises(TransientError, match="could not be read"):
        await connect(garbled).pull()


async def test_the_api_key_is_required():
    run = connect_with(Fireflies().source, FIREFLIES_CONFIG, {})
    with pytest.raises(ConnectorError, match="needs an API key"):
        await run.pull()


async def test_webhook_names_the_transcript_and_its_content_is_read_from_fireflies():
    service = Fireflies([fireflies_transcript(1)])
    run = connect(service)
    result = await run.webhook(fireflies_signed(event()))
    assert result.delivery_id == "ff1:meeting.transcribed:0"
    (upsert,) = result.events
    assert upsert.item.external_id == "ff1"
    assert service.queries()[0]["variables"] == {"id": "ff1"}
    run.assert_no_secret_leaked(result)


async def test_webhook_and_pull_describe_a_transcript_identically():
    service = Fireflies([fireflies_transcript(1)])
    pulled = await connect(service).pull()
    pushed = await connect(service).webhook(fireflies_signed(event()))
    assert pushed.events[0].item == pulled.upserts[0]


async def test_the_first_version_of_webhooks_is_understood_too():
    service = Fireflies([fireflies_transcript(1)])
    old = {"meetingId": "ff1", "eventType": "Transcription completed", "clientReferenceId": "x"}
    result = await connect(service).webhook(fireflies_signed(old))
    assert result.events[0].item.external_id == "ff1"
    assert result.delivery_id == "ff1:Transcription completed:0"


async def test_a_reprocessed_meeting_is_a_new_delivery_and_a_retry_is_not():
    service = Fireflies([fireflies_transcript(1)])
    run = connect(service)
    first = await run.webhook(fireflies_signed(event(reprocessed_at=111)))
    retry = await run.webhook(fireflies_signed(event(reprocessed_at=111, timestamp=1772730000000)))
    again = await run.webhook(fireflies_signed(event(reprocessed_at=222)))
    summarized = await run.webhook(fireflies_signed(event(name="meeting.summarized")))
    assert len(first.events) == 1
    assert retry.events == ()
    assert run.replayed == ["ff1:meeting.transcribed:111"]
    assert len(again.events) == 1
    assert len(summarized.events) == 1


async def test_events_that_change_no_transcript_are_acknowledged_without_requests():
    service = Fireflies()
    result = await connect(service).webhook(fireflies_signed(event(name="meeting.bot_joined")))
    assert result.events == ()
    assert service.source.requests == []


async def test_a_transcript_that_is_gone_or_not_ready_yields_nothing():
    service = Fireflies([fireflies_transcript(2, sentences=[])])
    run = connect(service)
    assert (await run.webhook(fireflies_signed(event("ff404")))).events == ()
    assert (await run.webhook(fireflies_signed(event("ff2")))).events == ()


@pytest.mark.parametrize(
    "tamper",
    [
        lambda r: WebhookRequest(body=r.body, headers={}),
        lambda r: WebhookRequest(body=r.body.replace(b"ff1", b"ff9"), headers=r.headers),
        lambda r: WebhookRequest(body=r.body, headers={"X-Hub-Signature": "sha256=" + "0" * 64}),
        lambda r: WebhookRequest(
            body=r.body, headers={"X-Hub-Signature": r.header("x-hub-signature")[7:]}
        ),
        lambda r: WebhookRequest(body=r.body, headers={"X-Hub-Signature": "sha1=" + "0" * 40}),
    ],
    ids=["unsigned", "tampered-body", "wrong-signature", "no-prefix", "wrong-algorithm"],
)
async def test_bad_or_missing_signatures_are_rejected_before_anything_is_read(tamper):
    service = Fireflies([fireflies_transcript(1)])
    with pytest.raises(WebhookRejectedError) as raised:
        await connect(service).webhook(tamper(fireflies_signed(event())))
    assert raised.value.status_code == 401
    assert service.source.requests == []


async def test_signature_made_with_another_secret_is_rejected():
    with pytest.raises(WebhookRejectedError, match="does not match"):
        await connect(Fireflies()).webhook(fireflies_signed(event(), secret="guessed"))


async def test_the_signature_is_accepted_in_capital_letters():
    request = fireflies_signed(event())
    shouting = WebhookRequest(
        body=request.body, headers={"X-Hub-Signature": request.header("x-hub-signature").upper()}
    )
    service = Fireflies([fireflies_transcript(1)])
    assert (await connect(service).webhook(shouting)).events


async def test_nothing_is_accepted_without_a_signing_secret():
    run = connect_with(Fireflies().source, FIREFLIES_CONFIG, {"api_key": "k-123456"})
    with pytest.raises(WebhookRejectedError, match="no signing secret"):
        await run.webhook(fireflies_signed(event(), secret=""))


async def test_authentic_but_unusable_requests_need_the_api_key_or_are_refused():
    run = connect_with(Fireflies().source, FIREFLIES_CONFIG, {"webhook_secret": FIREFLIES_SECRET})
    with pytest.raises(ConnectorError, match="needs an API key"):
        await run.webhook(fireflies_signed(event()))
    for body in (b"not json", b"[1]", b'{"event": "meeting.transcribed"}'):
        with pytest.raises(WebhookRejectedError) as raised:
            await connect(Fireflies()).webhook(fireflies_signed(body))
        assert raised.value.status_code == 400
