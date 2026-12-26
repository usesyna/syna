"""Two Syna servers for the tests of linked servers, and one that only claims to be Syna.

The home server is the application under test. The other one is a process of its own, with a
database of its own, reached over HTTP: nothing is shared between the two but what they say.
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
from psycopg import sql

from syna.config import get_settings
from syna.oauth import LINK_CALLBACK_PATH

from .conftest import (
    BACKEND_DIR,
    PASSWORD,
    SETUP_TOKEN,
    TEST_DATABASE_URL,
    Actor,
    require_test_database,
)

OTHER_DATABASE = f"{TEST_DATABASE_URL.database}_other"


def _dsn(database: str) -> str:
    url = TEST_DATABASE_URL.set(drivername="postgresql", database=database)
    return url.render_as_string(hide_password=False)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@dataclass
class OtherServer:
    """A Syna server in another process, and direct access to its database."""

    origin: str
    env: dict[str, str] = field(default_factory=dict)
    admin: httpx.AsyncClient | None = None

    def client(self, **kwargs) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=f"{self.origin}/api/v1", timeout=30, **kwargs)

    def sql(self, statement: str, *values: object) -> list[tuple]:
        with psycopg.connect(_dsn(OTHER_DATABASE), autocommit=True) as conn:
            cursor = conn.execute(statement, values)
            return cursor.fetchall() if cursor.description else []

    async def person(self, name: str, workspace_id: str, **invite: object) -> httpx.AsyncClient:
        """A new account there, in a workspace of the admin, signed in."""
        assert self.admin is not None
        email = f"{name}-{uuid.uuid4().hex[:8]}@other.example"
        invited = await self.admin.post(
            f"/workspaces/{workspace_id}/invites",
            json={"email": email, "role": "editor", "clearance_rank": 10, **invite},
        )
        assert invited.status_code == 201, invited.text
        client = self.client()
        accepted = await client.post(
            f"/auth/invites/{invited.json()['token']}/accept",
            json={"name": name, "password": PASSWORD},
        )
        assert accepted.status_code == 200, accepted.text
        return client

    async def accept_links(self, on: bool) -> None:
        assert self.admin is not None
        changed = await self.admin.patch("/instance/settings", json={"accept_links": on})
        assert changed.status_code == 200, changed.text


# Every test links it from one address: more often than it lets one address register.
_SERVE = """
import sys, uvicorn
from syna.oauth import endpoints
endpoints.registrations.limit = 10_000
uvicorn.run("syna.main:app", port=int(sys.argv[1]), log_level="warning")
"""


def run_other_server() -> Iterator[OtherServer]:
    require_test_database(OTHER_DATABASE, "the other server")
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        found = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (OTHER_DATABASE,))
        if found.fetchone() is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(OTHER_DATABASE)))
    with psycopg.connect(_dsn(OTHER_DATABASE), autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    port = _free_port()
    origin = f"http://localhost:{port}"
    url = TEST_DATABASE_URL.set(database=OTHER_DATABASE).render_as_string(hide_password=False)
    env = os.environ | {
        "SYNA_DATABASE_URL": url,
        "SYNA_PUBLIC_BASE_URL": origin,
        "SYNA_SETUP_TOKEN": SETUP_TOKEN,
        "SYNA_SECRET_KEY": "the-key-of-the-other-server",
        # A route that is off answers before it looks at who asks.
        "SYNA_SYNCED_BLOCKS_ENABLED": "true",
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR, env=env, check=True, capture_output=True,
    )  # fmt: skip
    process = subprocess.Popen(
        [sys.executable, "-c", _SERVE, str(port)],
        cwd=BACKEND_DIR, env=env,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 90
        while True:
            try:
                if httpx.get(f"{origin}/api/v1/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert process.poll() is None, "the other server stopped"
            assert time.monotonic() < deadline, "the other server did not start"
            time.sleep(0.2)
        yield OtherServer(origin, env)
    finally:
        process.terminate()
        process.wait(timeout=20)


def command(*args: str, env: dict[str, str] | None = None, stdin: str = "") -> str:
    """Run the command line as an operator does: in a process that has loaded nothing else."""
    done = subprocess.run(
        [sys.executable, "-m", "syna.cli", *args],
        cwd=BACKEND_DIR, env=env or os.environ, input=stdin, capture_output=True, text=True,
        timeout=120,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr[-800:]
    return done.stdout


async def allow_linking(monkeypatch, admin: Actor, **settings: object) -> None:
    """The home server lets people link servers of this machine."""
    monkeypatch.setattr(get_settings(), "linked_allowed_hosts", ["localhost"])
    response = await admin.client.patch(
        "/instance/settings", json={"linking": "everyone", **settings}
    )
    assert response.status_code == 200, response.text


async def start(actor: Actor, address: str) -> str:
    response = await actor.client.post("/linked-servers", json={"address": address})
    assert response.status_code == 200, response.text
    return response.json()["url"]


async def approve(there: httpx.AsyncClient, url: str, *, read_only: bool = False) -> str:
    """Approve on the other server, as its person: the address the browser goes back to."""
    asked = await there.get(url)
    assert asked.status_code == 302, asked.text
    request_id = parse_qs(urlsplit(asked.headers["location"]).query)["request"][0]
    approved = await there.post(
        f"/oauth/requests/{request_id}/approve",
        json={"workspace_id": None, "read_only": read_only, "include_conversations": True},
        headers={"Origin": str(there.base_url).removesuffix("/api/v1/")},
    )
    assert approved.status_code == 200, approved.text
    return approved.json()["redirect_to"]


async def come_back(actor: Actor, redirect: str) -> dict[str, str]:
    """Follow the browser back to the home server: what the settings page is told."""
    parts = urlsplit(redirect)
    assert parts.path == LINK_CALLBACK_PATH
    back = await actor.client.get(f"/linked-servers/callback?{parts.query}")
    assert back.status_code == 302, back.text
    told = parse_qs(urlsplit(back.headers["location"]).query)
    return {key: values[0] for key, values in told.items()}


async def link(actor: Actor, there: httpx.AsyncClient, origin: str, **choices: bool) -> str:
    told = await come_back(actor, await approve(there, await start(actor, origin), **choices))
    assert "linked" in told, told
    return told["linked"]


# --- A server that is not what it says -----------------------------------------


type Answering = Callable[[asyncio.StreamWriter], Awaitable[None]]


@dataclass
class Hostile:
    """Speaks just enough of the protocol to be linked, then answers what a test tells it."""

    origin: str = ""
    # Raw answers by path, the query aside.
    answers: dict[str, bytes | Answering] = field(default_factory=dict)
    seen: list[tuple[str, str, dict[str, str], bytes]] = field(default_factory=list)

    def json(self, path: str, body: object, status: str = "200 OK") -> None:
        self.answers[path] = http_answer(json.dumps(body).encode(), status=status)

    def hello(self, **changes: object) -> dict:
        return {
            "product": "syna",
            "issuer": self.origin,
            "protocol": 1,
            "oldest_protocol": 1,
            "abilities": [
                "browse", "pages", "files", "databases", "edit_rows", "search", "notifications",
            ],
            **changes,
        }  # fmt: skip

    def tokens(self, name: str = "one", **changes: object) -> dict:
        return {
            "access_token": f"access-token-{name}",
            "refresh_token": f"refresh-token-{name}",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": "linked",
            **changes,
        }

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
            method, target, _ = head[0].split(" ")
            headers = {
                name.lower(): value.strip()
                for name, _, value in (line.partition(":") for line in head[1:] if line)
            }
            body = await reader.readexactly(int(headers.get("content-length", 0)))
            self.seen.append((method, target, headers, body))
            answer = self.answers.get(urlsplit(target).path, http_answer(b"", status="404 No"))
            if isinstance(answer, bytes):
                writer.write(answer)
                await writer.drain()
            else:
                await answer(writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


def http_answer(
    body: bytes,
    *,
    status: str = "200 OK",
    content_type: str = "application/json",
    headers: dict[str, str] | None = None,
) -> bytes:
    lines = [f"HTTP/1.1 {status}", f"Content-Type: {content_type}"]
    lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
    lines += [f"Content-Length: {len(body)}", "Connection: close", "", ""]
    return "\r\n".join(lines).encode() + body


@asynccontextmanager
async def hostile_server() -> AsyncIterator[Hostile]:
    hostile = Hostile()
    server = await asyncio.start_server(hostile.serve, "127.0.0.1", 0)
    hostile.origin = f"http://localhost:{server.sockets[0].getsockname()[1]}"
    hostile.json("/api/v1/linked/hello", hostile.hello())
    hostile.json("/api/v1/oauth/register", {"client_id": "home"}, "201 Created")
    hostile.json("/api/v1/oauth/token", hostile.tokens())
    hostile.json("/api/v1/oauth/revoke", {})
    hostile.json(
        "/api/v1/linked/me",
        hostile.hello(name="Mallory", email="m@hostile.example", read_only=False),
    )
    try:
        yield hostile
    finally:
        server.close()


async def link_hostile(actor: Actor, hostile: Hostile) -> str:
    url = await start(actor, hostile.origin)
    state = parse_qs(urlsplit(url).query)["state"][0]
    told = await come_back(
        actor, f"http://home{LINK_CALLBACK_PATH}?code=c&state={state}&iss={hostile.origin}"
    )
    assert "linked" in told, told
    return told["linked"]
