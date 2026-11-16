import logging
import uuid
from importlib.metadata import EntryPoint

import httpx
import pytest
from sdk_sample import API, NotesConnector, RenameOutput, note_item
from syna_connector_sdk import (
    ENTRY_POINT_GROUP,
    AuthenticationError,
    Capability,
    Checkpoint,
    CheckResult,
    ItemUpsert,
    TransientError,
    WebhookRejectedError,
    WebhookResult,
    hmac_sha256,
)
from syna_connector_sdk import testing as testing_module
from syna_connector_sdk.testing import (
    ConnectorContract,
    ConnectorTester,
    MockSource,
    PullResult,
    assert_pull_contract,
    webhook_request,
)

SECRETS = {"token": "t0ken-value", "webhook_secret": "wh-s3cret"}


def notes_source() -> MockSource:
    source = MockSource()
    source.add(
        "GET",
        f"{API}/notes",
        params={"after": 0},
        json=[{"id": 1, "title": "One"}, {"id": 2, "title": "Two"}],
        headers={"Link": f'<{API}/notes?after=2>; rel="next"'},
    )
    source.add("GET", f"{API}/notes?after=2", json=[{"id": 3, "deleted": True}])
    source.add("GET", f"{API}/notes", json=[])
    return source


def signed(payload: dict, delivery: str = "d-1"):
    return webhook_request(
        payload,
        headers={"X-Notes-Delivery": delivery},
        secret=SECRETS["webhook_secret"],
        signature_header="X-Notes-Signature",
    )


def notes_tester(source: MockSource | None = None) -> ConnectorTester:
    return ConnectorTester(NotesConnector(), source=source or notes_source(), secrets=SECRETS)


async def get(source: MockSource, url: str) -> httpx.Response:
    async with httpx.AsyncClient(transport=source.transport) as client:
        return await client.get(url)


async def test_mock_source_prefers_the_most_specific_route():
    source = MockSource()
    source.add("GET", f"{API}/things", json="any")
    source.add("GET", f"{API}/things", params={"page": 2}, json="second")
    assert (await get(source, f"{API}/things?page=2&per_page=5")).json() == "second"
    assert (await get(source, f"{API}/things?page=3")).json() == "any"
    assert [str(request.url) for request in source.requests] == [
        f"{API}/things?page=2&per_page=5",
        f"{API}/things?page=3",
    ]


async def test_mock_source_serves_queued_answers_in_order():
    source = MockSource()
    source.add("GET", f"{API}/flaky", status=503)
    source.add("GET", f"{API}/flaky", text="fine", headers={"X-Served": "2"})
    responses = [await get(source, f"{API}/flaky") for _ in range(3)]
    assert [response.status_code for response in responses] == [503, 200, 200]
    assert responses[1].text == "fine"
    assert responses[1].headers["X-Served"] == "2"


async def test_mock_source_matches_the_json_body_of_a_post():
    source = MockSource()
    source.add("POST", f"{API}/search", json="any")
    source.add("POST", f"{API}/search", match_json={"page": 2}, json="second")
    async with httpx.AsyncClient(transport=source.transport) as client:
        second = await client.post(f"{API}/search", json={"page": 2})
        other = await client.post(f"{API}/search", json={"page": 3})
        plain = await client.post(f"{API}/search", content=b"not json")
    assert (second.json(), other.json(), plain.json()) == ("second", "any", "any")


async def test_mock_source_queues_answers_of_equal_body_routes():
    source = MockSource()
    source.add("POST", f"{API}/search", match_json={"q": "a"}, json="first")
    source.add("POST", f"{API}/search", match_json={"q": "a"}, json="then")
    async with httpx.AsyncClient(transport=source.transport) as client:
        answers = [(await client.post(f"{API}/search", json={"q": "a"})).json() for _ in range(3)]
    assert answers == ["first", "then", "then"]


async def test_mock_source_accepts_a_handler():
    source = MockSource()
    source.add("POST", f"{API}/echo", handler=lambda r: httpx.Response(201, content=r.content))
    async with httpx.AsyncClient(transport=source.transport) as client:
        response = await client.post(f"{API}/echo", content=b"ping")
    assert (response.status_code, response.content) == (201, b"ping")


async def test_mock_source_refuses_unknown_requests():
    with pytest.raises(AssertionError, match=r"Unexpected request.*GET https://notes.test/nope"):
        await get(MockSource(), f"{API}/nope")


async def test_pull_collects_events_and_the_final_cursor():
    run = notes_tester()
    result = await run.pull()
    assert [item.external_id for item in result.upserts] == ["note-1", "note-2"]
    assert result.deletes == ["note-3"]
    assert result.checkpoints == [{"after": 2}, {"after": 3}]
    assert result.cursor == {"after": 3}
    assert [request.url.params["after"] for request in run.source.requests] == ["0", "2"]
    run.assert_no_secret_leaked(result)


async def test_pull_resumes_from_a_cursor():
    run = notes_tester()
    result = await run.pull({"after": 3})
    assert result.events == []
    assert result.cursor == {"after": 3}
    assert run.source.requests[0].url.params["after"] == "3"


async def test_pull_errors_are_raised_or_returned_with_the_progress():
    def failing() -> MockSource:
        source = MockSource()
        source.add(
            "GET",
            f"{API}/notes",
            params={"after": 0},
            json=[{"id": 1, "title": "One"}],
            headers={"Link": f'<{API}/notes?after=1>; rel="next"'},
        )
        source.add("GET", f"{API}/notes?after=1", status=500)
        return source

    with pytest.raises(TransientError):
        await notes_tester(failing()).pull()

    run = notes_tester(failing())
    result = await run.pull(raise_errors=False)
    assert isinstance(result.error, TransientError)
    assert result.cursor == {"after": 1}
    assert len(run.sleeps) == 3


def test_pull_contract_requires_a_final_checkpoint():
    upsert = ItemUpsert(note_item({"id": 1, "title": "One"}))
    assert_pull_contract(PullResult(events=[]))
    assert_pull_contract(PullResult(events=[upsert, Checkpoint({"after": 1})]))
    with pytest.raises(AssertionError, match="must end with a Checkpoint"):
        assert_pull_contract(PullResult(events=[Checkpoint({"after": 1}), upsert]))
    with pytest.raises(AssertionError, match="only ItemUpsert"):
        assert_pull_contract(PullResult(events=[upsert.item]))


async def test_check_reports_raised_errors_as_a_result():
    source = MockSource()
    source.add("GET", f"{API}/me", status=401)
    source.add("GET", f"{API}/me", json={"login": "ada"})
    run = notes_tester(source)
    failed = await run.check()
    assert failed.ok is False
    assert failed.message == AuthenticationError("The source rejected the credentials.").message
    assert failed.fix
    assert await run.check() == CheckResult.success()


async def test_discover_estimate_and_action():
    source = MockSource()
    source.add("GET", f"{API}/notebooks", json=[{"id": "nb1", "name": "Work"}])
    source.add("PATCH", f"{API}/notes/7", json={"url": f"{API}/n/7"})
    run = notes_tester(source)
    assert [(r.id, r.name) for r in await run.discover()] == [("nb1", "Work")]
    assert await run.estimate() is None
    output = await run.action("rename_note", {"note_id": "7", "title": "New"})
    assert output == RenameOutput(url=f"{API}/n/7")
    assert source.requests[-1].headers["Authorization"] == "Bearer t0ken-value"
    run.assert_no_secret_leaked(output)


def test_webhook_request_signs_the_exact_body():
    request = signed({"id": 5, "title": "Five"})
    assert request.header("content-type") == "application/json"
    assert request.header("X-Notes-Signature") == hmac_sha256("wh-s3cret", request.body)
    raw = webhook_request(b"raw", secret="k", signature_header="X-Sig", signature_prefix="v1=")
    assert raw.body == b"raw"
    assert raw.header("x-sig") == "v1=" + hmac_sha256("k", b"raw")
    assert webhook_request("text", query={"token": "abc"}).query == {"token": "abc"}


async def test_webhook_delivery_and_replay():
    run = notes_tester()
    request = signed({"id": 5, "title": "Five"})
    first = await run.webhook(request)
    assert [event.item.external_id for event in first.events] == ["note-5"]
    assert first.delivery_id == "d-1"

    replay = await run.webhook(request)
    assert replay == WebhookResult(delivery_id="d-1")
    assert run.replayed == ["d-1"]

    other = await run.webhook(signed({"id": 6, "title": "Six"}, delivery="d-2"))
    assert len(other.events) == 1


async def test_webhook_with_a_bad_signature_is_rejected():
    request = webhook_request(
        {"id": 5, "title": "Five"}, secret="wrong", signature_header="X-Notes-Signature"
    )
    with pytest.raises(WebhookRejectedError):
        await notes_tester().webhook(request)


class LeakyConnector(NotesConnector):
    """Logs its token, sends it in the query string and stores it in the cursor."""

    async def check(self, ctx):
        logging.getLogger("leaky").info("token is %s", ctx.secrets.token.get_secret_value())
        return CheckResult.success()

    async def discover(self, ctx):
        token = ctx.secrets.token.get_secret_value()
        await ctx.request("GET", f"{API}/notebooks", params={"access_token": token})
        return []

    async def pull(self, ctx):
        yield Checkpoint({"token": ctx.secrets.token.get_secret_value()})


async def test_secret_leaks_are_detected():
    logged = ConnectorTester(LeakyConnector(), secrets=SECRETS)
    await logged.check()
    with pytest.raises(AssertionError, match="'token' appears in the logs"):
        logged.assert_no_secret_leaked()

    queried = ConnectorTester(LeakyConnector(), secrets=SECRETS)
    queried.source.add("GET", f"{API}/notebooks", json=[])
    await queried.discover()
    queried.logs.clear()
    with pytest.raises(AssertionError, match="'token' appears in a request URL"):
        queried.assert_no_secret_leaked()

    stored = ConnectorTester(LeakyConnector(), secrets=SECRETS)
    result = await stored.pull()
    with pytest.raises(AssertionError, match="'token' appears in the emitted data"):
        stored.assert_no_secret_leaked(result)


def register(monkeypatch, connector_class: type) -> None:
    value = f"{connector_class.__module__}:{connector_class.__name__}"
    found = [EntryPoint(name="notes", value=value, group=ENTRY_POINT_GROUP)]
    monkeypatch.setattr(testing_module, "entry_points", lambda group: found)


class TestNotesContract(ConnectorContract):
    connector = NotesConnector()
    secrets = SECRETS

    @pytest.fixture(autouse=True)
    def _registered(self, monkeypatch):
        register(monkeypatch, NotesConnector)

    def source(self):
        return notes_source()

    def webhook_request(self):
        return signed({"id": 5, "title": "Five"})


class RandomIds(NotesConnector):
    async def pull(self, ctx):
        yield ItemUpsert(note_item({"id": uuid.uuid4().hex, "title": "Random"}))
        yield Checkpoint({"after": 1})


class TrustsEveryone(NotesConnector):
    async def handle_webhook(self, ctx, request):
        return WebhookResult(events=[ItemUpsert(note_item(request.json()))])


class Untitled(NotesConnector):
    manifest = NotesConnector.manifest.model_copy(update={"sdk_version": "0.0.1"})


def broken(connector_class: type[NotesConnector]) -> ConnectorContract:
    class Contract(TestNotesContract):
        connector = connector_class()

    return Contract()


def test_contract_catches_unstable_ids():
    with pytest.raises(AssertionError, match="same external ids"):
        broken(RandomIds).test_pull_contract()


def test_contract_catches_unauthenticated_webhooks():
    with pytest.raises(AssertionError, match="without credentials was accepted"):
        broken(TrustsEveryone).test_webhook_contract()


def test_contract_catches_an_incompatible_manifest():
    with pytest.raises(AssertionError, match=r"targets SDK 0\.0\.1"):
        broken(Untitled).test_manifest_is_usable()


def test_contract_catches_a_missing_entry_point(monkeypatch):
    monkeypatch.setattr(testing_module, "entry_points", lambda group: [])
    with pytest.raises(AssertionError, match="no 'notes' entry point"):
        broken(NotesConnector).test_entry_point_is_registered()


def test_contract_skips_undeclared_capabilities():
    class WebhookOnly(NotesConnector.__mro__[1]):
        manifest = NotesConnector.manifest.model_copy(
            update={"capabilities": frozenset({Capability.WEBHOOK}), "discovery_field": None}
        )

        async def check(self, ctx):
            return CheckResult.success()

        async def handle_webhook(self, ctx, request):
            raise WebhookRejectedError("Never accepted.")

    class Contract(ConnectorContract):
        connector = WebhookOnly()

    Contract().test_pull_contract()
