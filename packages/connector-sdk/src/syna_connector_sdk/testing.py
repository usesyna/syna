"""Test helpers: run a connector against a mocked source, the way the engine will run it.

Nothing here touches the network: requests that the mocked source does not know fail the
test. See the README of the package for a walkthrough.
"""

import asyncio
import json as jsonlib
import logging
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from importlib.metadata import entry_points
from typing import Any, ClassVar
from uuid import uuid4

import httpx
from pydantic import BaseModel

from .connector import CheckResult, Connector, Estimate, Resource, Target
from .context import Context, FileReader, open_context
from .errors import ConnectorError, WebhookRejectedError
from .items import Checkpoint, Cursor, Event, Item, ItemDelete, ItemUpsert
from .manifest import Capability
from .registry import ENTRY_POINT_GROUP
from .version import SDK_VERSION, is_compatible
from .webhooks import WebhookRequest, WebhookResult, hmac_sha256

__all__ = [
    "ConnectorContract",
    "ConnectorTester",
    "MockSource",
    "PullResult",
    "assert_pull_contract",
    "target_finds",
    "webhook_request",
]

Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class _Route:
    method: str
    url: str
    params: dict[str, str]
    handler: Handler
    body: Any = None
    calls: int = 0

    @property
    def specificity(self) -> int:
        return len(self.params) + (self.body is not None)

    def matches(self, request: httpx.Request) -> bool:
        return (
            request.method == self.method
            and str(request.url.copy_with(query=None)) == self.url
            and all(request.url.params.get(key) == value for key, value in self.params.items())
            and (self.body is None or _json_body(request) == self.body)
        )


def _json_body(request: httpx.Request) -> Any:
    try:
        return jsonlib.loads(request.content)
    except ValueError:
        return None


class MockSource:
    """A fake HTTP API made of canned responses.

    ``add`` registers the answer to a method and URL. ``params`` narrows it to requests whose
    query string contains those values, and ``match_json`` to requests whose JSON body equals
    that value. The most specific match wins (more ``params``, or a ``match_json``, beats
    fewer). Among routes equally specific, answers are queued: they are served in the order
    they were registered and the last one repeats. A request that matches nothing fails the
    test.
    """

    def __init__(self) -> None:
        self._routes: list[_Route] = []
        #: Every request received, in order.
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._respond)

    def add(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        match_json: Any = None,
        status: int = 200,
        json: Any = None,
        text: str | None = None,
        headers: Mapping[str, str] | None = None,
        handler: Handler | None = None,
    ) -> None:
        """Register an answer, or a ``handler`` that builds it from the request."""
        parsed = httpx.URL(url)
        query = {**dict(parsed.params), **{k: str(v) for k, v in (params or {}).items()}}

        def canned(request: httpx.Request) -> httpx.Response:
            if text is not None:
                return httpx.Response(status, text=text, headers=headers)
            return httpx.Response(status, json=json, headers=headers)

        self._routes.append(
            _Route(
                method.upper(),
                str(parsed.copy_with(query=None)),
                query,
                handler or canned,
                match_json,
            )
        )

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        matching = [route for route in self._routes if route.matches(request)]
        if not matching:
            raise AssertionError(f"Unexpected request to the mocked source: {_show(request)}")
        specificity = max(route.specificity for route in matching)
        queue = [route for route in matching if route.specificity == specificity]
        route = next((route for route in queue if route.calls == 0), queue[-1])
        route.calls += 1
        return route.handler(request)


def _show(request: httpx.Request) -> str:
    return f"{request.method} {request.url}"


@dataclass
class PullResult:
    """What a pull emitted, with the views a test usually asserts on."""

    events: list[Event]
    start_cursor: Cursor = field(default_factory=dict)
    #: The error that ended the run, when ``raise_errors`` was turned off.
    error: ConnectorError | None = None

    @property
    def upserts(self) -> list[Item]:
        return [event.item for event in self.events if isinstance(event, ItemUpsert)]

    @property
    def deletes(self) -> list[str]:
        return [event.external_id for event in self.events if isinstance(event, ItemDelete)]

    @property
    def checkpoints(self) -> list[Cursor]:
        return [event.cursor for event in self.events if isinstance(event, Checkpoint)]

    @property
    def cursor(self) -> Cursor:
        """The cursor the engine holds after the run: the last checkpoint, if any."""
        return self.checkpoints[-1] if self.checkpoints else self.start_cursor


def assert_pull_contract(result: PullResult) -> None:
    """Assert what every pull owes the engine, whatever the source."""
    for event in result.events:
        assert isinstance(event, ItemUpsert | ItemDelete | Checkpoint), (
            f"pull yielded {event!r}: only ItemUpsert, ItemDelete and Checkpoint are allowed"
        )
    if result.events and result.error is None:
        assert isinstance(result.events[-1], Checkpoint), (
            "pull must end with a Checkpoint, otherwise the last items are read again on every run"
        )


def target_finds(target: Target, item: Item) -> bool:
    """Whether Syna finds ``item`` (as a pull emits it) from ``target``, the way it matches."""

    def same(expected: Any, actual: Any) -> bool:
        if isinstance(expected, str) and isinstance(actual, str):
            return expected.lower() == actual.lower()
        return expected == actual

    return (
        (target.external_id is None or target.external_id == item.external_id)
        and (target.title is None or same(target.title, item.title))
        and (target.type is None or target.type == item.type)
        and all(
            key in item.metadata and same(value, item.metadata[key])
            for key, value in (target.metadata or {}).items()
        )
    )


def webhook_request(
    payload: Any = None,
    *,
    headers: Mapping[str, str] | None = None,
    query: Mapping[str, str] | None = None,
    secret: str | None = None,
    signature_header: str | None = None,
    signature_prefix: str = "",
) -> WebhookRequest:
    """Build an incoming webhook request.

    ``payload`` is sent as it is when given as bytes or text, else encoded as JSON. With
    ``secret`` and ``signature_header`` the body is signed with HMAC-SHA256 and the hex
    digest, preceded by ``signature_prefix``, is added under that header.
    """
    if isinstance(payload, bytes):
        body = payload
    elif isinstance(payload, str):
        body = payload.encode()
    else:
        body = jsonlib.dumps(payload).encode()
    all_headers = {"Content-Type": "application/json", **(headers or {})}
    if secret is not None and signature_header is not None:
        all_headers[signature_header] = signature_prefix + hmac_sha256(secret, body)
    return WebhookRequest(body=body, headers=all_headers, query=dict(query or {}))


class ConnectorTester:
    """Runs the operations of a connector like the engine, against a ``MockSource``.

    Waits (backoff, rate limits) are recorded in ``sleeps`` instead of slept, and everything
    logged while an operation runs is kept in ``logs``.
    """

    def __init__(
        self,
        connector: Connector,
        *,
        source: MockSource | None = None,
        config: Mapping[str, Any] | None = None,
        secrets: Mapping[str, Any] | None = None,
        files: FileReader | None = None,
    ) -> None:
        self.connection_id = str(uuid4())
        self.connector = connector
        self.source = source or MockSource()
        self.config = dict(config or {})
        self.secrets = dict(secrets or {})
        self.files = files
        self.sleeps: list[float] = []
        self.logs: list[str] = []
        #: Delivery identifiers dropped by ``webhook`` because they, or their replay key,
        #: had been seen before.
        self.replayed: list[str] = []
        self._deliveries: set[str] = set()

    async def check(self) -> CheckResult:
        """Run ``check``; a raised ``ConnectorError`` becomes a failed result."""
        try:
            return await self._run(self.connector.check)
        except ConnectorError as error:
            return CheckResult.from_error(error)

    async def discover(self) -> list[Resource]:
        return await self._run(self.connector.discover)

    async def estimate(self) -> Estimate | None:
        return await self._run(self.connector.estimate)

    async def pull(self, cursor: Cursor | None = None, *, raise_errors: bool = True) -> PullResult:
        """Run a pull from ``cursor`` to the end and collect its events.

        With ``raise_errors=False`` a ``ConnectorError`` ends the run quietly and is returned
        in ``PullResult.error`` next to the events emitted before it.
        """
        result = PullResult(events=[], start_cursor=dict(cursor or {}))

        async def collect(ctx: Context) -> None:
            try:
                async for event in self.connector.pull(ctx):
                    result.events.append(event)
            except ConnectorError as error:
                if raise_errors:
                    raise
                result.error = error

        await self._run(collect, cursor=cursor)
        assert_pull_contract(result)
        return result

    async def webhook(self, request: WebhookRequest) -> WebhookResult:
        """Deliver a request. A delivery identifier or replay key seen before yields no
        events, like the engine; the request answers ``already_received`` the same way."""

        async def received(delivery_id: str | None, replay_key: str | None) -> bool:
            return bool(({delivery_id, replay_key} - {None}) & self._deliveries)

        request = replace(request, received=received)
        result: WebhookResult = await self._run(
            lambda ctx: self.connector.handle_webhook(ctx, request)
        )
        keys = {result.delivery_id, result.replay_key} - {None}
        if keys & self._deliveries:
            self.replayed.append(result.delivery_id or result.replay_key or "")
            return WebhookResult(delivery_id=result.delivery_id, replay_key=result.replay_key)
        self._deliveries.update(key for key in keys if key)
        return result

    async def action(self, name: str, data: Mapping[str, Any] | BaseModel) -> BaseModel:
        return await self._run(lambda ctx: self.connector.run_action(ctx, name, data))

    def assert_no_secret_leaked(self, *outputs: Any) -> None:
        """Assert that no secret value shows up in the logs, the URLs or ``outputs``."""
        haystacks = {
            "the logs": "\n".join(self.logs),
            "a request URL": "\n".join(str(request.url) for request in self.source.requests),
            "the emitted data": "\n".join(_dump(output) for output in outputs),
        }
        for name, value in self.secrets.items():
            if not isinstance(value, str) or not value:
                continue
            for where, text in haystacks.items():
                assert value not in text, f"the secret '{name}' appears in {where}"

    async def _run(self, operation: Callable[[Context], Any], cursor: Cursor | None = None) -> Any:
        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        with _captured_logs(self.logs):
            async with open_context(
                self.connector.manifest,
                config=self.config,
                secrets=self.secrets,
                connection_id=self.connection_id,
                files=self.files,
                cursor=cursor,
                transport=self.source.transport,
                sleep=sleep,
            ) as ctx:
                return await operation(ctx)


def _dump(value: Any) -> str:
    if isinstance(value, PullResult):
        return _dump(value.events)
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    if isinstance(value, ItemUpsert):
        return value.item.model_dump_json()
    if isinstance(value, Checkpoint):
        return jsonlib.dumps(value.cursor)
    if isinstance(value, WebhookResult):
        return _dump(list(value.events))
    if isinstance(value, list | tuple):
        return "\n".join(_dump(entry) for entry in value)
    return str(value)


@contextmanager
def _captured_logs(into: list[str]) -> Iterator[None]:
    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            into.append(self.format(record))

    root = logging.getLogger()
    handler = Collector(level=logging.DEBUG)
    previous = root.level
    root.addHandler(handler)
    # Capture what a verbose production setup would write, not only warnings.
    root.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        root.setLevel(previous)
        root.removeHandler(handler)


def _event_ids(events: Any) -> list[tuple[str, str]]:
    ids = []
    for event in events:
        if isinstance(event, ItemUpsert):
            ids.append(("upsert", event.item.external_id))
        elif isinstance(event, ItemDelete):
            ids.append(("delete", event.external_id))
    return ids


class ConnectorContract:
    """Contract tests every connector should pass. Subclass it in a test module::

        class TestContract(ConnectorContract):
            connector = MyConnector()
            config = {"projects": ["DOCS"]}
            secrets = {"token": "test-token"}

            def source(self):
                source = MockSource()
                source.add("GET", "https://api.example.com/items", json=[...])
                return source

    pytest collects the ``test_*`` methods. They are plain functions, so no async plugin is
    needed. Checks for a capability the connector does not declare pass trivially.
    """

    #: The connector under test.
    connector: ClassVar[Connector]
    #: A valid configuration and matching secrets (fake values).
    config: ClassVar[Mapping[str, Any]] = {}
    secrets: ClassVar[Mapping[str, Any]] = {}

    def source(self) -> MockSource:
        """The mocked source of a first sync holding a few items. Built anew on every call."""
        return MockSource()

    def webhook_request(self) -> WebhookRequest | None:
        """A valid, authenticated webhook request that produces at least one event."""
        return None

    def _tester(self) -> ConnectorTester:
        return ConnectorTester(
            self.connector, source=self.source(), config=self.config, secrets=self.secrets
        )

    def test_manifest_is_usable(self) -> None:
        manifest = self.connector.manifest
        assert is_compatible(manifest.sdk_version), (
            f"the manifest targets SDK {manifest.sdk_version}, the installed one is {SDK_VERSION}"
        )
        jsonlib.dumps(manifest.describe())
        for model in (manifest.config_model, manifest.secrets_model):
            for name, info in model.model_fields.items():
                assert all((info.title, info.description)), (
                    f"{model.__name__}.{name} needs a title and a description: "
                    "the setup form shows them to the admin"
                )
        for action in self.connector.actions():
            assert re.fullmatch(r"[a-z][a-z0-9_]*", action.name), (
                f"action name {action.name!r} must be snake_case"
            )
            assert action.description.strip(), f"action {action.name} needs a description"
            jsonlib.dumps(action.describe())

    def test_entry_point_is_registered(self) -> None:
        key = self.connector.manifest.key
        registered = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
        assert key in registered, (
            f"no '{key}' entry point in the '{ENTRY_POINT_GROUP}' group: declare it in "
            "pyproject.toml and reinstall the package"
        )
        assert registered[key].load() is type(self.connector)

    def test_pull_contract(self) -> None:
        if Capability.PULL not in self.connector.manifest.capabilities:
            return

        async def scenario() -> None:
            first_run = self._tester()
            first = await first_run.pull()
            assert first.upserts, "source() must describe a source holding at least one item"
            first_run.assert_no_secret_leaked(first)

            again = await self._tester().pull()
            assert _event_ids(again.events) == _event_ids(first.events), (
                "two syncs of the same source must emit the same external ids in the same "
                "order: derive them from the source, never from time or random values"
            )

            resumed_run = self._tester()
            resumed = await resumed_run.pull(first.cursor)
            resumed_run.assert_no_secret_leaked(resumed)

        asyncio.run(scenario())

    def test_webhook_contract(self) -> None:
        if Capability.WEBHOOK not in self.connector.manifest.capabilities:
            return
        request = self.webhook_request()
        assert request is not None, "override webhook_request() with a valid signed request"

        async def scenario() -> None:
            tester = self._tester()
            accepted = await tester.webhook(request)
            assert accepted.events, "webhook_request() must produce at least one event"
            tester.assert_no_secret_leaked(accepted)

            same = await self._tester().webhook(request)
            assert _event_ids(same.events) == _event_ids(accepted.events)
            assert same.delivery_id == accepted.delivery_id

            anonymous = WebhookRequest(body=request.body)
            try:
                await self._tester().webhook(anonymous)
            except WebhookRejectedError:
                pass
            else:
                raise AssertionError(
                    "a request without credentials was accepted: verify the signature or "
                    "the shared secret before reading the payload"
                )

        asyncio.run(scenario())
