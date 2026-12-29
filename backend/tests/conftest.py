"""Test harness.

Tests run against a dedicated PostgreSQL database on the server of
``SYNA_DATABASE_URL``. Its name comes from ``SYNA_TEST_DATABASE`` (default
``syna_test``), so several suites can run at the same time on different
databases. The schema is dropped and rebuilt with the Alembic migrations once
per run, and every table is truncated after each test.

Workers started by tests never defer the periodic tasks of the domains: which
of them are due depends on the wall clock, and their jobs would mix with those
of the test. A test that needs them asks for the ``periodic_tasks`` fixture.
"""

import asyncio
import base64
import gc
import hashlib
import json
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from httpx import ASGITransport, AsyncClient, Response
from procrastinate.worker import Worker
from psycopg import sql
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event, make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.pool import Pool
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

BACKEND_DIR = Path(__file__).resolve().parents[1]


class _TestEnv(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SYNA_", env_file=BACKEND_DIR.parent / ".env", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://syna:syna@localhost:5440/syna"
    test_database: str = "syna_test"


# The only databases a run may wipe: every table is truncated after each test.
TEST_DATABASE_PREFIXES = ("syna_test", "syna_e2e")


def require_test_database(name: str | None, where: str) -> None:
    """End the whole run, before anything touches it, unless ``name`` is a test database."""
    if not (name or "").startswith(TEST_DATABASE_PREFIXES):
        pytest.exit(
            f"Refusing to run the tests: {where} uses the database {name!r}, which is not a test "
            f"database (its name must start with {' or '.join(TEST_DATABASE_PREFIXES)})",
            returncode=2,
        )


# Connection parameters that would choose a database other than the one of the URL path.
_DATABASE_SELECTORS = {"dbname", "database", "service", "servicefile"}


def database_of(url: object, where: str) -> str | None:
    """The database of ``url``, ending the run when its query could select another one."""
    url = make_url(url)
    selectors = sorted(_DATABASE_SELECTORS & {key.lower() for key in url.query})
    if selectors:
        pytest.exit(
            f"Refusing to run the tests: {where} chooses its database with {', '.join(selectors)} "
            "besides its path",
            returncode=2,
        )
    return url.database


_env = _TestEnv()
require_test_database(_env.test_database, "SYNA_TEST_DATABASE")
database_of(_env.database_url, "SYNA_DATABASE_URL")
TEST_DATABASE_URL = make_url(_env.database_url).set(database=_env.test_database)
# The databases a connection of the run may be on; the backup tests add their restore target.
TEST_DATABASES = {TEST_DATABASE_URL.database}


def require_connected_to_test_database(
    current: str | None, where: str, expected: str | None = None
) -> None:
    """End the run unless ``current``, read on the connection itself, is ``expected`` (or,
    without it, one of the test databases)."""
    require_test_database(current, where)
    allowed = {expected} if expected else TEST_DATABASES
    if current not in allowed:
        pytest.exit(
            f"Refusing to run the tests: {where} is connected to {current!r}, not one of "
            f"{sorted(allowed)}",
            returncode=2,
        )


@event.listens_for(Pool, "connect")
def _check_new_connection(dbapi_connection: object, _record: object) -> None:
    """Every connection the run opens through SQLAlchemy (the app, workers, migrations)."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SELECT current_database()")
        current = cursor.fetchone()[0]
    finally:
        cursor.close()
        # The check opened a transaction: end it, so the connection can still change its mode.
        dbapi_connection.rollback()
    require_connected_to_test_database(current, "a connection")


# The application reads its settings on import: point it at the test database
# and make it independent from the developer's .env.
os.environ["SYNA_DATABASE_URL"] = TEST_DATABASE_URL.render_as_string(hide_password=False)
os.environ["SYNA_PUBLIC_BASE_URL"] = "http://localhost:5180"
os.environ["SYNA_CORS_ORIGINS"] = ""
# No test reaches the address service.
os.environ["SYNA_GEOCODER_URL"] = ""
os.environ["SYNA_SETUP_TOKEN"] = SETUP_TOKEN = "test-setup-token"

from syna import security  # noqa: E402
from syna.auth import token_usage  # noqa: E402
from syna.auth.principal import SESSION_COOKIE, Principal  # noqa: E402
from syna.auth.throttle import login_throttle  # noqa: E402
from syna.config import get_settings  # noqa: E402
from syna.db import Base, SessionLocal, engine  # noqa: E402
from syna.llm import config as llm_config  # noqa: E402
from syna.main import app  # noqa: E402
from syna.realtime.hub import cursor_of  # noqa: E402

from . import access_oracle  # noqa: E402


def require_app_on_test_database() -> None:
    """The settings and the engine of the application point at the test database: they are
    read once, so a module imported before this file would have kept the default one."""
    for where, url in (
        ("the app settings", get_settings().database_url),
        ("the app engine", engine.url),
    ):
        name = database_of(url, where)
        require_test_database(name, where)
        if name != TEST_DATABASE_URL.database:
            pytest.exit(
                f"Refusing to run the tests: {where} uses {name!r}, not "
                f"{TEST_DATABASE_URL.database!r}",
                returncode=2,
            )


require_app_on_test_database()

# Model providers come from each test, never from the developer's environment.
llm_config.get_environment = lambda: llm_config.ModelEnvironment.model_construct()

# Cheap argon2 parameters: the default cost would dominate the run time.
security._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
security._DUMMY_HASH = security._hasher.hash("dummy")

PASSWORD = "correct-horse-battery"


@pytest.hookimpl(trylast=True)
def pytest_collection_finish() -> None:
    """Leave the app and the tests, which live to the end, out of every garbage collection."""
    gc.collect()
    gc.freeze()
    gc.set_threshold(50_000, 20, 50)


def _libpq_dsn(database: str) -> str:
    url = TEST_DATABASE_URL.set(drivername="postgresql", database=database)
    return url.render_as_string(hide_password=False)


def rebuild_schema(revision: str = "head") -> None:
    name = TEST_DATABASE_URL.database
    with psycopg.connect(_libpq_dsn(name), autocommit=True) as conn:
        current = conn.execute("SELECT current_database()").fetchone()[0]
        require_connected_to_test_database(current, "the schema reset", name)
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    command.upgrade(Config(BACKEND_DIR / "alembic.ini"), revision)


# PostgreSQL counts dropped columns towards its limit of 1600 for a table, and every
# migration test that goes back and forth leaves some behind.
_MOST_COLUMNS = text(
    "SELECT coalesce(max(a.attnum), 0) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
    "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'"
)


async def _renew_worn_schema() -> None:
    async with engine.connect() as conn:
        used = await conn.scalar(_MOST_COLUMNS)
    if used > 800:
        await engine.dispose()
        await asyncio.to_thread(rebuild_schema)


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    require_app_on_test_database()
    name = TEST_DATABASE_URL.database
    require_test_database(name, "the test database")
    with psycopg.connect(_libpq_dsn("postgres"), autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    rebuild_schema()


_JOB_TABLES = ["procrastinate_jobs", "procrastinate_periodic_defers", "procrastinate_workers"]


async def _no_periodic_deferrer(self: Worker) -> None:
    await asyncio.Event().wait()  # idle until the worker cancels its side tasks


@pytest.fixture
def periodic_tasks() -> None:
    """Let the workers of this test defer the periodic tasks that are due."""


@pytest.fixture(autouse=True)
def _no_periodic_tasks(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Workers started by a test defer no periodic task unless it requests ``periodic_tasks``.

    Its own fixture, so that a module overriding ``_clean_state`` keeps it.
    """
    if "periodic_tasks" not in request.fixturenames:
        monkeypatch.setattr(Worker, "_periodic_deferrer", _no_periodic_deferrer)


@pytest.fixture(autouse=True)
async def _clean_state() -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await _require_on_test_database(conn)
        await conn.execute(text(f"TRUNCATE {', '.join(_JOB_TABLES)} CASCADE"))
    yield
    try:
        async with SessionLocal() as session:
            await access_oracle.verify(session)
    finally:
        await clean_state()
        await _renew_worn_schema()


async def _require_on_test_database(conn: AsyncConnection) -> None:
    current = await conn.scalar(text("SELECT current_database()"))
    require_connected_to_test_database(current, "the cleanup", TEST_DATABASE_URL.database)


async def clean_state() -> None:
    """Empty every table, for the next test."""
    require_app_on_test_database()
    login_throttle.clear()
    token_usage._pending.clear()
    tables = ", ".join([table.name for table in Base.metadata.sorted_tables] + _JOB_TABLES)
    async with engine.begin() as conn:
        await _require_on_test_database(conn)
        # The audit log rejects TRUNCATE; only the test cleanup lifts that, in its transaction.
        await conn.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER audit_events_no_truncate")
        )
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
        await conn.execute(text("ALTER TABLE audit_events ENABLE TRIGGER audit_events_no_truncate"))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


# Only sessions of the test database: other suites may share the server.
_LOCK_WAITS = text(
    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE NOT l.granted AND a.datname = current_database()"
)


async def wait_until_blocked(task: asyncio.Task) -> None:
    """Wait (up to 5 seconds) until ``task`` is done or some transaction waits for a lock.

    Used to interleave a request with a transaction a test holds open: the test
    starts the request, waits here, then commits.
    """
    deadline = time.monotonic() + 5
    async with engine.connect() as conn:
        while not task.done() and time.monotonic() < deadline:
            waiting = await conn.scalar(_LOCK_WAITS)
            await conn.rollback()
            if waiting:
                return
            await asyncio.sleep(0.01)


async def wait_for_waiters(count: int) -> None:
    """Wait (up to 5 seconds) until ``count`` locks of the test database are waited for."""
    deadline = time.monotonic() + 5
    async with engine.connect() as conn:
        while time.monotonic() < deadline:
            waiting = await conn.scalar(_LOCK_WAITS)
            await conn.rollback()
            if waiting >= count:
                return
            await asyncio.sleep(0.01)
    raise AssertionError(f"{count} transactions never waited for a lock")


@dataclass
class Actor:
    """A user of the instance with a logged-in HTTP client."""

    client: AsyncClient
    id: uuid.UUID
    email: str

    @property
    def principal(self) -> Principal:
        return Principal(user_id=self.id)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def app_code(client: AsyncClient, name: str = "Phone") -> dict[str, str]:
    """The code the browser gives the Syna app, with the verifier of the app."""
    verifier = "v" * 43
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    response = await client.post(
        "/auth/app/codes", json={"challenge": challenge, "name": name, "platform": "ios"}
    )
    assert response.status_code == 201, response.text
    return {"code": response.json()["code"], "verifier": verifier}


async def app_tokens(client: AsyncClient, name: str = "Phone") -> dict:
    response = await client.post("/auth/app/token", json=await app_code(client, name))
    assert response.status_code == 200, response.text
    return response.json()


class Api:
    """Builds the state of a test through the public API."""

    def __init__(self, make_client: Callable[..., AsyncClient]) -> None:
        self.client = make_client

    async def setup(self, email: str = "owner@example.com", name: str = "Olivia Owner") -> Actor:
        """First-time setup: the instance admin."""
        client = self.client()
        response = await client.post(
            "/auth/setup",
            json={"setup_token": SETUP_TOKEN, "email": email, "name": name, "password": PASSWORD},
        )
        assert response.status_code == 201, response.text
        return Actor(client, uuid.UUID(response.json()["user"]["id"]), email)

    async def app(self, actor: Actor, name: str = "Phone") -> AsyncClient:
        """The Syna app of this person, let in from their browser."""
        return self.client(headers=bearer((await app_tokens(actor.client, name))["access_token"]))

    async def create_workspace(self, actor: Actor, name: str) -> dict:
        response = await actor.client.post("/workspaces", json={"name": name})
        assert response.status_code == 201, response.text
        return response.json()

    async def invite(
        self,
        inviter: Actor,
        workspace_id: str,
        email: str,
        *,
        role: str = "editor",
        clearance_rank: int = 10,
    ) -> str:
        response = await inviter.client.post(
            f"/workspaces/{workspace_id}/invites",
            json={"email": email, "role": role, "clearance_rank": clearance_rank},
        )
        assert response.status_code == 201, response.text
        return response.json()["token"]

    async def join(
        self,
        inviter: Actor,
        workspace_id: str,
        email: str,
        *,
        role: str = "editor",
        clearance_rank: int = 10,
    ) -> Actor:
        """Invite a new person, who accepts by creating an account."""
        token = await self.invite(
            inviter, workspace_id, email, role=role, clearance_rank=clearance_rank
        )
        client = self.client()
        response = await client.post(
            f"/auth/invites/{token}/accept",
            json={"name": email.split("@")[0].title(), "password": PASSWORD},
        )
        assert response.status_code == 200, response.text
        return Actor(client, uuid.UUID(response.json()["user"]["id"]), email)

    async def add(
        self,
        inviter: Actor,
        workspace_id: str,
        actor: Actor,
        *,
        role: str = "editor",
        clearance_rank: int = 10,
    ) -> None:
        """Invite an existing user, who accepts while logged in."""
        token = await self.invite(
            inviter, workspace_id, actor.email, role=role, clearance_rank=clearance_rank
        )
        response = await actor.client.post(f"/auth/invites/{token}/accept", json={})
        assert response.status_code == 200, response.text

    async def create_project(self, actor: Actor, workspace_id: str, name: str, **fields) -> dict:
        payload = {"name": name, "default_level_rank": 10, **fields}
        response = await actor.client.post(f"/workspaces/{workspace_id}/projects", json=payload)
        assert response.status_code == 201, response.text
        return response.json()

    async def default_project(self, actor: Actor, workspace_id: str) -> dict:
        response = await actor.client.get(f"/workspaces/{workspace_id}/projects")
        assert response.status_code == 200, response.text
        return next(project for project in response.json() if project["is_default"])

    async def audit(self, reader: Actor, workspace_id: str | None = None, **filters) -> list[dict]:
        """Events of a workspace, or the instance-level ones, newest first."""
        url = f"/workspaces/{workspace_id}/audit" if workspace_id else "/instance/audit"
        response = await reader.client.get(url, params={"limit": 200, **filters})
        assert response.status_code == 200, response.text
        return response.json()["items"]

    async def token(self, actor: Actor, **fields) -> tuple[AsyncClient, dict]:
        """Create a personal access token; returns a client using it and the API response."""
        response = await actor.client.post("/auth/tokens", json={"name": "test", **fields})
        assert response.status_code == 201, response.text
        created = response.json()
        return self.client(headers={"Authorization": f"Bearer {created['token']}"}), created


async def check_error_body(response: Response) -> None:
    """Every error response of the suite has a stable code (see ``syna.errors``)."""
    if response.status_code < 400:
        return
    await response.aread()
    if (
        response.status_code == 404
        and response.request.method == "GET"
        and response.request.url.path.startswith("/api/v1/public/sites/check/s/")
    ):
        # The web server forwards this HTML fallback for unavailable published pages.
        assert response.headers["content-type"].startswith("text/html")
        assert response.text.startswith("<!doctype html>")
        return
    body = response.json()
    assert isinstance(body.get("code"), str), (response.url, body)
    assert body["code"], (response.url, body)
    assert isinstance(body.get("detail"), str), (response.url, body)
    assert isinstance(body.get("params"), dict), (response.url, body)


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    clients: list[AsyncClient] = []

    def make_client(**kwargs) -> AsyncClient:
        client = AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/api/v1",
            event_hooks={"response": [check_error_body]},
            **kwargs,
        )
        clients.append(client)
        return client

    yield Api(make_client)
    for client in clients:
        await client.aclose()


@pytest.fixture
def anonymous(api: Api) -> AsyncClient:
    return api.client()


@dataclass
class World:
    """Two company workspaces of the same instance.

    Acme: owner, admin (clearance 20), editor (10), viewer (0); projects
    General (visible to the workspace) and Secret (private, no explicit member).
    Other: owner, outsider (editor, 30) and Acme's editor as viewer (30).
    """

    owner: Actor
    admin: Actor
    editor: Actor
    viewer: Actor
    outsider: Actor
    acme: str
    other: str
    general: str
    secret: str
    other_general: str


@pytest.fixture
async def world(api: Api) -> World:
    owner = await api.setup()
    acme = (await api.create_workspace(owner, "Acme"))["id"]
    other = (await api.create_workspace(owner, "Other"))["id"]
    admin = await api.join(owner, acme, "admin@example.com", role="admin", clearance_rank=20)
    editor = await api.join(owner, acme, "editor@example.com", role="editor", clearance_rank=10)
    viewer = await api.join(owner, acme, "viewer@example.com", role="viewer", clearance_rank=0)
    outsider = await api.join(owner, other, "outsider@example.com", clearance_rank=30)
    await api.add(owner, other, editor, role="viewer", clearance_rank=30)
    return World(
        owner=owner,
        admin=admin,
        editor=editor,
        viewer=viewer,
        outsider=outsider,
        acme=acme,
        other=other,
        general=(await api.default_project(owner, acme))["id"],
        secret=(await api.create_project(owner, acme, "Secret", visibility="private"))["id"],
        other_general=(await api.default_project(owner, other))["id"],
    )


@pytest.fixture
async def andreas(api: Api, world: World) -> tuple[Actor, Actor]:
    first = await api.join(world.owner, world.acme, "andrea@one.example")
    second = await api.join(world.owner, world.acme, "andrea@two.example")
    for member in (first, second):
        renamed = await member.client.patch("/auth/me", json={"name": "Andrea Rossi"})
        assert renamed.status_code == 200, renamed.text
    return first, second


# --- Realtime streams -------------------------------------------------------


# Seconds a test waits for a frame before failing.
FRAME_TIMEOUT = 5


class Stream:
    """A WebSocket client of the realtime stream."""

    def __init__(self, socket: ClientConnection, hello: dict) -> None:
        self.socket = socket
        self.hello = hello

    async def next(self) -> dict:
        """The next frame, heartbeats aside. Fails when nothing arrives in time."""
        while True:
            frame = json.loads(await asyncio.wait_for(self.socket.recv(), FRAME_TIMEOUT))
            if frame["type"] != "heartbeat":
                return frame

    async def expect(self, type: str) -> dict:
        """The next frame of this type, skipping the others."""
        while True:
            frame = await self.next()
            if frame["type"] == type:
                return frame

    async def until(self, type: str) -> list[dict]:
        """Every frame up to and including the next one of this type."""
        frames = []
        while not frames or frames[-1]["type"] != type:
            frames.append(await self.next())
        return frames

    async def send(self, **message: object) -> None:
        await self.socket.send(json.dumps(message))

    async def closed(self) -> int:
        """Wait for the server to close the stream; returns the close code."""
        try:
            while True:
                await asyncio.wait_for(self.socket.recv(), FRAME_TIMEOUT)
        except ConnectionClosed as closed:
            return closed.rcvd.code if closed.rcvd else 1006

    async def close(self) -> None:
        await self.socket.close()


class Streams:
    """Opens streams against the application served on a local port."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.open: list[Stream] = []

    async def connect(
        self, actor: Actor, *, cursor: str | int | None = None, url: str | None = None, **options
    ) -> Stream:
        """``cursor``: one received from the stream, or a position of the log (a test)."""
        if isinstance(cursor, int):
            cursor = cursor_of(cursor)
        target = (url or self.url) + (f"?cursor={quote(cursor)}" if cursor is not None else "")
        if "Authorization" in actor.client.headers:
            # The Syna app: a ticket in the place of the cookie.
            asked = await actor.client.post("/auth/app/socket-tickets", json={"path": "/realtime"})
            options["subprotocols"] = ["syna", f"syna.ticket.{asked.json()['ticket']}"]
            options["origin"] = "capacitor://localhost"
        else:
            cookie = actor.client.cookies.get(SESSION_COOKIE)
            options["additional_headers"] = {"Cookie": f"{SESSION_COOKIE}={cookie}"}
        socket = await connect(target, **options)
        stream = Stream(socket, json.loads(await asyncio.wait_for(socket.recv(), FRAME_TIMEOUT)))
        self.open.append(stream)
        return stream


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self.ready = asyncio.Event()

    async def startup(self, sockets: list | None = None) -> None:
        await super().startup(sockets=sockets)
        self.ready.set()


@asynccontextmanager
async def serve_app(application) -> AsyncIterator[str]:
    """Serve an ASGI application on a free local port; yields its WebSocket base URL."""
    server = _Server(
        uvicorn.Config(application, host="127.0.0.1", port=0, log_level="warning", lifespan="off")
    )
    task = asyncio.create_task(server.serve())
    await asyncio.wait_for(server.ready.wait(), FRAME_TIMEOUT)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


@pytest.fixture
async def streams() -> AsyncIterator[Streams]:
    async with serve_app(app) as url:
        opened = Streams(f"{url}/api/v1/realtime")
        yield opened
        for stream in opened.open:
            await stream.close()
