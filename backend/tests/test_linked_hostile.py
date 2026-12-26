"""What a linked server that means harm, or is broken, can do here: nothing.

The other server of these tests is a socket that answers with any bytes a test wants.
"""

import asyncio
import ipaddress
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from syna import crypto, net
from syna.config import get_settings
from syna.db import SessionLocal
from syna.linked import client, service
from syna.linked import router as linked_router
from syna.linked.document import MAX_DEPTH, safe_document
from syna.linked.limits import Slots
from syna.linked.models import LinkedServer, LinkedServerRevocation
from syna.oauth import LINK_CALLBACK_PATH

from .conftest import BACKEND_DIR, World
from .linked_support import (
    Hostile,
    allow_linking,
    come_back,
    hostile_server,
    http_answer,
    link_hostile,
    start,
)

SERVER = uuid.UUID(int=7)
PAGE = uuid.uuid4()
FILE = uuid.uuid4()
PAGE_INFO = {
    "id": str(PAGE), "title": "Gardens", "kind": "doc", "level_rank": 0,
    "workspace_id": str(uuid.uuid4()), "project_id": str(uuid.uuid4()), "breadcrumbs": [],
    "updated_at": "2026-12-01T10:00:00Z",
}  # fmt: skip


@pytest.fixture
async def hostile() -> AsyncIterator[Hostile]:
    linked_router.requests.clear()
    linked_router.starts.clear()
    async with hostile_server() as server:
        yield server


@pytest.fixture
async def linked(world: World, hostile: Hostile, monkeypatch: pytest.MonkeyPatch) -> str:
    await allow_linking(monkeypatch, world.owner)
    return f"/linked-servers/{await link_hostile(world.editor, hostile)}"


async def _refused(world: World, url: str) -> str:
    response = await world.editor.client.get(url)
    assert response.status_code == 502, response.text
    assert response.headers["content-type"] == "application/json"
    return response.json()["code"]


# --- Renewing -----------------------------------------------------------------


_WORKER = """
import asyncio, sys, uuid
from syna.linked.service import Link, access_token
link = Link(uuid.UUID(sys.argv[1]), uuid.uuid4(), sys.argv[2], False, frozenset())
print(asyncio.run(access_token(link)))
"""


async def _worker(server_id: str, origin: str) -> str:
    """Another process of this server using the same link: the token it goes on with."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _WORKER, server_id, origin,
        cwd=BACKEND_DIR, env=os.environ | {"SYNA_LINKED_ALLOWED_HOSTS": "localhost"},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, err = await process.communicate()
    assert process.returncode == 0, err.decode()[-500:]
    return out.decode().strip()


async def test_two_workers_renew_a_link_once(world: World, hostile: Hostile, linked: str) -> None:
    server_id = linked.rsplit("/", 1)[1]
    async with SessionLocal() as session:
        server = await session.get_one(LinkedServer, uuid.UUID(server_id))
        server.access_expires_at = server.created_at
        await session.commit()
    asked = 0

    async def renew_once(writer: asyncio.StreamWriter) -> None:
        # As a real server: a refresh token is spent the moment it arrives.
        nonlocal asked
        asked += 1
        if asked > 1:
            writer.write(http_answer(b'{"error": "invalid_grant"}', status="400 Bad"))
            return
        await asyncio.sleep(3)
        writer.write(http_answer(json.dumps(hostile.tokens("two")).encode()))

    hostile.answers["/api/v1/oauth/token"] = renew_once
    workers = await asyncio.gather(*(_worker(server_id, hostile.origin) for _ in range(3)))
    assert workers == ["access-token-two"] * 3
    assert asked == 1
    [server] = (await world.editor.client.get("/linked-servers")).json()
    assert server["state"] == "linked"


async def test_a_worker_that_stops_while_renewing_does_not_block_the_link(
    world: World, hostile: Hostile, linked: str
) -> None:
    async with SessionLocal() as session:
        server = await session.get_one(LinkedServer, uuid.UUID(linked.rsplit("/", 1)[1]))
        server.access_expires_at = server.renewing_until = server.created_at
        await session.commit()
    hostile.json("/api/v1/oauth/token", hostile.tokens("two"))
    hostile.json("/api/v1/workspaces", [])
    assert (await world.editor.client.get(f"{linked}/workspaces")).status_code == 200
    assert hostile.seen[-1][2]["authorization"] == "Bearer access-token-two"


# --- Ending -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (http_answer(b'{"error": "invalid_grant"}', status="400 Bad"), "linked.ended"),
        (http_answer(b'{"error": "invalid_client"}', status="401 No"), "linked.ended"),
        (http_answer(b'{"error": "invalid_target"}', status="400 Bad"), "linked.invalid"),
        (http_answer(b'{"error": "login_required"}', status="401 No"), "linked.invalid"),
        (http_answer(b"<h1>Sign in</h1>", status="401 No", content_type="text/html"),
         "linked.invalid"),
        (http_answer(b"", status="503 Later"), "linked.unreachable"),
    ],
)  # fmt: skip
async def test_a_link_ends_only_when_that_server_says_so(
    world: World, hostile: Hostile, linked: str, answer: bytes, code: str
) -> None:
    async with SessionLocal() as session:
        server = await session.get_one(LinkedServer, uuid.UUID(linked.rsplit("/", 1)[1]))
        server.access_expires_at = server.created_at
        await session.commit()
    hostile.answers["/api/v1/oauth/token"] = answer
    hostile.json("/api/v1/workspaces", [])
    editor = world.editor.client
    assert (await editor.get(f"{linked}/workspaces")).json()["code"] == code
    ended = code == "linked.ended"
    [server] = (await editor.get("/linked-servers")).json()
    assert server["state"] == ("ended" if ended else "linked")
    async with SessionLocal() as session:
        given_back = list(await session.scalars(select(LinkedServerRevocation.client_id)))
    # Whatever is left of it there ends too.
    assert given_back == (["home"] if ended else [])
    if not ended:
        hostile.json("/api/v1/oauth/token", hostile.tokens("two"))
        assert (await editor.get(f"{linked}/workspaces")).status_code == 200


async def test_a_refusal_in_front_of_that_server_is_not_the_end_of_the_link(
    world: World, hostile: Hostile, linked: str
) -> None:
    hostile.answers["/api/v1/workspaces"] = http_answer(b"", status="401 No")
    hostile.answers[f"/api/v1/attachments/{FILE}/content"] = http_answer(b"", status="401 No")
    editor = world.editor.client
    for path in ("workspaces", f"files/{FILE}"):
        assert (await editor.get(f"{linked}/{path}")).json()["code"] == "linked.invalid"
    assert (await editor.get("/linked-servers")).json()[0]["state"] == "linked"


@pytest.mark.parametrize(
    ("answer", "told"),
    [
        (http_answer(b"", status="200 OK"), True),
        (http_answer(b'{"error": "invalid_client"}', status="401 No"), True),
        # A proxy in front of it that asks for a password of its own.
        (http_answer(b"<h1>Sign in</h1>", status="401 No", content_type="text/html"), False),
        (http_answer(b'{"error": "login_required"}', status="401 No"), False),
        (http_answer(b"<h1>Sign in</h1>", content_type="text/html"), False),
    ],
)
async def test_a_grant_is_given_back_when_that_server_says_so(
    world: World, hostile: Hostile, linked: str, answer: bytes, told: bool
) -> None:
    hostile.answers["/api/v1/oauth/revoke"] = answer
    gone = await world.editor.client.delete(linked)
    assert gone.json() == {"told": told}
    async with SessionLocal() as session:
        waiting = list(await session.scalars(select(LinkedServerRevocation.attempts)))
    # What was not confirmed is tried again.
    assert waiting == ([] if told else [1])


# --- Answers ------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        http_answer(b"<script>alert(1)</script>", content_type="text/html"),
        http_answer(b"[]", content_type="text/plain"),
        http_answer(b"not json"),
        http_answer(b"[" * 200_000),
        http_answer(b"[NaN]"),
        http_answer(b'["\\ud800"]'),
        http_answer(b'{"id": 1}'),
        http_answer(json.dumps([{"id": "../../etc", "name": "x"}]).encode()),
        http_answer(b"[]", headers={"Content-Encoding": "gzip"}),
        http_answer(b"", status="302 Found", headers={"Location": "http://localhost/elsewhere"}),
        http_answer(b"", status="307 T", headers={"Location": "http://169.254.169.254/latest"}),
    ],
)
async def test_an_answer_that_is_not_the_one_asked_for_is_refused(
    world: World, hostile: Hostile, linked: str, answer: bytes
) -> None:
    hostile.answers["/api/v1/workspaces"] = answer
    before = len(hostile.seen)
    assert await _refused(world, f"{linked}/workspaces") == "linked.invalid"
    # One question, and no other because of what it answered.
    assert len(hostile.seen) == before + 1


async def test_a_huge_or_endless_answer_is_given_up_on(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 100_000)
    sent = 0

    async def endless(writer: asyncio.StreamWriter) -> None:
        nonlocal sent
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n[")
        while True:
            writer.write(b" " * 10_000)
            await writer.drain()
            sent += 10_000

    hostile.answers["/api/v1/workspaces"] = endless
    assert await _refused(world, f"{linked}/workspaces") == "linked.invalid"
    assert sent < 20_000_000
    hostile.answers["/api/v1/workspaces"] = http_answer(b"[" + b" " * 200_000 + b"]")
    assert await _refused(world, f"{linked}/workspaces") == "linked.invalid"


def _page(size: int) -> dict:
    return _doc({"type": "paragraph", "content": [{"type": "text", "text": "x" * size}]})


@pytest.mark.parametrize(
    ("path", "megabytes", "code"),
    [
        ("content", 3, 200), ("content", 5, 502), ("children", 3, 502), ("references", 3, 502),
    ],
)  # fmt: skip
async def test_only_the_text_of_a_page_may_be_long(
    world: World, hostile: Hostile, linked: str, path: str, megabytes: int, code: int
) -> None:
    base, size = f"/api/v1/pages/{PAGE}", megabytes * 1024 * 1024
    hostile.json(base, PAGE_INFO)
    bodies: dict[str, object] = {
        "content": {"content": _page(1)}, "children": [], "references": {"mentions": []},
    }  # fmt: skip
    more = "x" * size
    bodies[path] = {
        "content": {"content": _page(size)},
        "children": [PAGE_INFO | {"more": more}],
        "references": {"mentions": [], "more": more},
    }[path]
    for name, body in bodies.items():
        hostile.json(f"{base}/{name}", body)
    answer = await world.editor.client.get(f"{linked}/pages/{PAGE}")
    assert answer.status_code == code, answer.text[:300]


async def test_long_answers_are_read_one_at_a_time_and_off_the_loop(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever they are for: once parsed, an answer takes many times its size."""
    now = most = 0
    threads = set()
    plain = client._json

    def slow(body: bytes) -> object:
        nonlocal now, most
        if len(body) > client.LONG_ANSWER_BYTES:
            now += 1
            most = max(most, now)
            threads.add(threading.get_ident())
            time.sleep(0.05)
            now -= 1
        return plain(body)

    monkeypatch.setattr(client, "_json", slow)
    other = f"/linked-servers/{await link_hostile(world.owner, hostile)}"
    hostile.answers["/api/v1/workspaces"] = http_answer(b"[" + b" " * 300_000 + b"]")
    answers = await asyncio.gather(
        *(world.editor.client.get(f"{linked}/workspaces") for _ in range(5)),
        *(world.owner.client.get(f"{other}/workspaces") for _ in range(5)),
    )
    assert [answer.json() for answer in answers] == [[]] * 10
    assert most == 1
    assert threading.get_ident() not in threads


async def test_long_answers_on_their_way_are_few(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "_long_of_all", Slots(1))
    monkeypatch.setattr(client, "ANSWER_TIMEOUT", 1.0)

    async def stuck(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n[")
        writer.write(b" " * 300_000)
        await writer.drain()
        await asyncio.sleep(3)

    hostile.answers["/api/v1/workspaces"] = stuck
    editor = world.editor.client
    answers = await asyncio.gather(*(editor.get(f"{linked}/workspaces") for _ in range(3)))
    assert {answer.json()["code"] for answer in answers} == {"linked.slow"}
    # Room again, and a short one never waited for it.
    hostile.answers["/api/v1/workspaces"] = http_answer(b"[" + b" " * 300_000 + b"]")
    assert (await editor.get(f"{linked}/workspaces")).status_code == 200


async def test_a_slow_answer_is_given_up_on_even_when_it_keeps_dripping(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "ANSWER_TIMEOUT", 0.5)

    async def drip(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n[")
        while True:
            writer.write(b" ")
            await writer.drain()
            await asyncio.sleep(0.05)

    hostile.answers["/api/v1/workspaces"] = drip
    started = time.monotonic()
    assert await _refused(world, f"{linked}/workspaces") == "linked.slow"
    assert time.monotonic() - started < 5
    # The rest of the app does not wait for it.
    assert (await world.editor.client.get("/workspaces")).status_code == 200


async def test_a_server_that_is_off_says_so_on_its_own_routes_only(
    world: World, hostile: Hostile, linked: str
) -> None:
    async def hang_up(writer: asyncio.StreamWriter) -> None:
        writer.close()

    hostile.answers["/api/v1/workspaces"] = hang_up
    assert await _refused(world, f"{linked}/workspaces") == "linked.unreachable"
    hostile.answers["/api/v1/workspaces"] = http_answer(
        b"<h1>Bad gateway</h1>", status="503 Down", content_type="text/html"
    )
    assert await _refused(world, f"{linked}/workspaces") == "linked.unreachable"
    [server] = (await world.editor.client.get("/linked-servers")).json()
    assert server["state"] == "linked"


async def test_a_refusal_is_told_in_words_of_this_server(
    world: World, hostile: Hostile, linked: str
) -> None:
    """Its codes would sign the person out here, or say something untrue of this server."""
    for status, code in (("403 No", "workspace.two_step_required"), ("404 No", "<img src=x>")):
        body = {"code": code, "detail": "Call +1 555 to unlock", "params": {"a": "b"}}
        hostile.json("/api/v1/workspaces", body, status)
        response = await world.editor.client.get(f"{linked}/workspaces")
        assert response.status_code == int(status[:3])
        assert response.json()["code"] == "linked.refused"
        assert "555" not in response.text
        assert "<img" not in response.text
    # Not a 401 of this server either: that is a session that ended.
    hostile.json("/api/v1/workspaces", {"code": "auth.invalid_token"}, "401 No")
    response = await world.editor.client.get(f"{linked}/workspaces")
    assert response.status_code == 502
    assert response.json()["code"] == "linked.invalid"


# --- What it receives and what comes back -------------------------------------


async def test_nothing_of_the_browser_goes_out_and_no_header_comes_back(
    world: World, hostile: Hostile, linked: str
) -> None:
    hostile.answers["/api/v1/workspaces"] = http_answer(
        b"[]",
        headers={
            "Set-Cookie": "syna_session=stolen; Path=/",
            "Access-Control-Allow-Origin": "*",
            "Clear-Site-Data": '"*"',
            "X-Other": "1",
        },
    )
    response = await world.editor.client.get(
        f"{linked}/workspaces",
        headers={"X-Forwarded-For": "10.0.0.9", "Referer": "http://home/w/secret", "X-Own": "1"},
    )
    assert response.status_code == 200
    for name in ("set-cookie", "access-control-allow-origin", "clear-site-data", "x-other"):
        assert name not in response.headers
    assert response.headers["cache-control"] == "private, no-store"
    _, _, headers, _ = hostile.seen[-1]
    assert headers.keys() <= {
        "host", "accept", "accept-encoding", "user-agent", "authorization", "connection",
    }  # fmt: skip
    assert headers["authorization"] == "Bearer access-token-one"
    assert headers["accept-encoding"] == "identity"


async def test_only_the_routes_written_here_are_asked(
    world: World, hostile: Hostile, linked: str
) -> None:
    before = len(hostile.seen)
    for path in (
        "/instance/settings",
        "/auth/tokens",
        "/workspaces/../auth/tokens",
        "/workspaces/%2e%2e%2fauth%2ftokens",
        "/pages/..%2f..%2fauth",
        f"/pages/{PAGE}/content",
        f"/pages/{PAGE}%3Fx=1",
        "/files/https:%2f%2fevil.example",
    ):
        response = await world.editor.client.get(linked + path)
        assert response.status_code in (404, 422), path
    for method in ("PUT", "DELETE", "POST"):
        response = await world.editor.client.request(method, f"{linked}/pages/{PAGE}")
        assert response.status_code == 405
    assert len(hostile.seen) == before


async def test_tokens_and_codes_stay_out_of_answers_and_logs(
    world: World, hostile: Hostile, linked: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    hostile.json("/api/v1/workspaces", [])
    response = await world.editor.client.get(f"{linked}/workspaces")
    listed = await world.editor.client.get("/linked-servers")
    for text in (response.text, listed.text, caplog.text):
        assert "access-token" not in text
        assert "refresh-token" not in text
    line = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("ip", "GET", "/api/v1/linked-servers/callback?code=c0de&state=st4te", "1.1", 302), None,
    )  # fmt: skip
    for rule in logging.getLogger("uvicorn.access").filters:
        rule.filter(line)
    assert "c0de" not in line.getMessage()
    assert "st4te" not in line.getMessage()


# --- Files --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "shown", "inline"),
    [
        ("text/html", "application/octet-stream", False),
        ("image/svg+xml", "application/octet-stream", False),
        ("application/pdf", "application/octet-stream", False),
        ("image/png, text/html", "application/octet-stream", False),
        ("image/png", "image/png", True),
    ],
)
async def test_a_file_has_a_type_that_cannot_run(
    world: World, hostile: Hostile, linked: str, sent: str, shown: str, inline: bool
) -> None:
    hostile.answers[f"/api/v1/attachments/{FILE}/content"] = http_answer(
        b"<script>1</script>",
        content_type=sent,
        headers={
            "Content-Disposition": "inline; filename*=UTF-8''..%2F%0D%0ASet-Cookie%3A%20a.html",
            "Content-Security-Policy": "default-src *",
            "Set-Cookie": "syna_session=stolen",
        },
    )
    response = await world.editor.client.get(f"{linked}/files/{FILE}")
    assert response.status_code == 200
    assert response.headers["content-type"] == shown
    assert response.headers["content-disposition"].startswith("inline" if inline else "attachment")
    assert "/" not in response.headers["content-disposition"].replace("UTF-8''", "")
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "set-cookie" not in response.headers


async def test_a_file_that_redirects_or_is_too_large_is_refused(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "MAX_FILE_BYTES", 1000)
    path = f"/api/v1/attachments/{FILE}/content"
    hostile.answers[path] = http_answer(
        b"", status="302 Found", headers={"Location": "http://localhost:1/x"}
    )
    assert await _refused(world, f"{linked}/files/{FILE}") == "linked.invalid"
    hostile.answers[path] = http_answer(b"x" * 1001, content_type="image/png")
    assert await _refused(world, f"{linked}/files/{FILE}") == "linked.invalid"


# --- Addresses ----------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "http://syna.example.org",
        "https://127.0.0.1",
        "https://[::1]",
        "https://10.0.0.8",
        "https://192.168.1.4:8443",
        "https://169.254.169.254",
        "https://[::ffff:10.0.0.8]",
        "https://0.0.0.0",
        "https://metadata.internal.example",
        "https://half.example",
    ],
)
async def test_addresses_of_the_inside_are_refused(
    world: World, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked_router.starts.clear()
    await allow_linking(monkeypatch, world.owner)
    monkeypatch.setattr(get_settings(), "linked_allowed_hosts", [])
    names = {
        "metadata.internal.example": ["169.254.169.254"],
        # One public address does not vouch for the other.
        "half.example": ["93.184.215.14", "10.0.0.8"],
    }

    async def resolve(host: str, port: int) -> list:
        return [ipaddress.ip_address(address) for address in names[host]]

    monkeypatch.setattr(net, "_resolve", resolve)
    response = await world.editor.client.post("/linked-servers", json={"address": address})
    assert response.status_code in (422, 502), response.text
    assert response.json()["code"] in ("linked.blocked", "linked.unreachable")


@pytest.mark.parametrize(
    "address",
    ["", "ftp://a.example", "https://user:pw@a.example", "javascript:alert(1)", "https://", "a b"],
)
async def test_what_is_not_an_address_is_refused(
    world: World, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked_router.starts.clear()
    await allow_linking(monkeypatch, world.owner)
    response = await world.editor.client.post("/linked-servers", json={"address": address})
    assert response.status_code == 422


async def test_a_name_that_moves_to_the_inside_is_refused_when_it_is_asked(
    world: World, hostile: Hostile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address is checked for every connection, and is the one connected to."""
    await allow_linking(monkeypatch, world.owner)
    # By address, not by name: the name is resolved and what it gives is checked.
    monkeypatch.setattr(get_settings(), "linked_allowed_hosts", ["127.0.0.1/32"])
    port = hostile.origin.rsplit(":", 1)[1]
    now = ["127.0.0.1"]
    asked = []

    async def resolve(host: str, port: int) -> list:
        asked.append(host)
        return [ipaddress.ip_address(address) for address in now]

    monkeypatch.setattr(net, "_resolve", resolve)
    monkeypatch.setattr(net, "check_url", lambda url, **_: url)
    origin = f"http://moving.example:{port}"
    hostile.json("/api/v1/workspaces", [])
    answer = await client.call(origin, "GET", "/api/v1/workspaces")
    assert answer.body == []
    assert asked == ["moving.example"], "resolved once: nothing can change in between"
    now[:] = ["10.0.0.8"]
    with pytest.raises(client.LinkFailure):
        await client.call(origin, "GET", "/api/v1/workspaces")


# --- Linking ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"product": "other"}, "linked.invalid"),
        ({"issuer": "https://bank.example"}, "linked.invalid"),
        ({"abilities": "all"}, "linked.invalid"),
        ({"protocol": 7, "oldest_protocol": 5}, "linked.newer"),
        ({"protocol": 0}, "linked.invalid"),
    ],
)
async def test_a_server_that_does_not_fit_is_not_linked(
    world: World,
    hostile: Hostile,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict,
    code: str,
) -> None:
    await allow_linking(monkeypatch, world.owner)
    hostile.json("/api/v1/linked/hello", hostile.hello(**changes))
    response = await world.editor.client.post("/linked-servers", json={"address": hostile.origin})
    assert response.json()["code"] == code
    assert [path for _, path, _, _ in hostile.seen] == ["/api/v1/linked/hello"]


@pytest.mark.parametrize(
    ("me", "tokens"),
    [
        ({"name": "Mal\x00lory"}, {}),
        ({"email": "m\x00@hostile.example"}, {}),
        ({"abilities": ["browse", "pa\x00ges"]}, {}),
        ({"name": "Mal\nlory"}, {}),
        # Tokens that cannot be used are tokens all the same.
        ({}, {"scope": "mcp"}),
        ({}, {"expires_in": "soon"}),
    ],
)
async def test_a_link_that_cannot_be_kept_is_given_back(
    world: World, hostile: Hostile, monkeypatch: pytest.MonkeyPatch, me: dict, tokens: dict
) -> None:
    await allow_linking(monkeypatch, world.owner)
    account = {"name": "Mallory", "email": "m@hostile.example", "read_only": False}
    hostile.json("/api/v1/linked/me", hostile.hello(**account | me))
    hostile.json("/api/v1/oauth/token", hostile.tokens(**tokens))
    assert await _link_error(world, hostile) == "invalid"
    await _given_back("refresh-token-one")


async def test_a_link_this_server_fails_to_keep_is_given_back(
    world: World, hostile: Hostile, monkeypatch: pytest.MonkeyPatch
) -> None:
    await allow_linking(monkeypatch, world.owner)

    async def fail(*_: object, **__: object) -> None:
        raise RuntimeError("the audit log is full")

    monkeypatch.setattr(service, "_record", fail)
    with pytest.raises(RuntimeError):
        await _link_error(world, hostile)
    await _given_back("refresh-token-one")


async def _link_error(world: World, hostile: Hostile) -> str | None:
    url = await start(world.editor, hostile.origin)
    state = parse_qs(urlsplit(url).query)["state"][0]
    back = f"http://home{LINK_CALLBACK_PATH}?code=c&state={state}&iss={hostile.origin}"
    return (await come_back(world.editor, back)).get("link_error")


async def _given_back(refresh: str) -> None:
    async with SessionLocal() as session:
        assert list(await session.scalars(select(LinkedServer.id))) == []
        [stored] = await session.scalars(select(LinkedServerRevocation.refresh_token))
    assert crypto.decrypt(stored) == refresh


async def test_a_newer_server_offers_what_both_know(
    world: World, hostile: Hostile, monkeypatch: pytest.MonkeyPatch
) -> None:
    await allow_linking(monkeypatch, world.owner)
    me = hostile.hello(
        protocol=9, abilities=["browse", "telepathy"], name="M", email="m@x.example",
        read_only=False,
    )  # fmt: skip
    hostile.json("/api/v1/linked/me", me)
    base = f"/linked-servers/{await link_hostile(world.editor, hostile)}"
    hostile.json("/api/v1/workspaces", [])
    assert (await world.editor.client.get(f"{base}/workspaces")).status_code == 200
    before = len(hostile.seen)
    missing = await world.editor.client.get(f"{base}/search", params={"q": "x"})
    assert missing.json()["code"] == "linked.not_offered"
    assert len(hostile.seen) == before


async def test_one_person_cannot_flood(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    hostile.json("/api/v1/workspaces", [])
    monkeypatch.setattr(linked_router.requests, "limit", 3)
    linked_router.requests.clear()
    codes = [(await world.editor.client.get(f"{linked}/workspaces")).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def _slots(monkeypatch: pytest.MonkeyPatch, *, link: int, person: int, wait: float) -> None:
    monkeypatch.setattr(linked_router, "per_link", Slots(link))
    monkeypatch.setattr(linked_router, "per_person", Slots(person))
    monkeypatch.setattr(linked_router, "WAIT_FOR_A_SLOT", wait)


async def test_many_requests_at_once_take_turns(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page with many pictures asks for all of them together."""
    _slots(monkeypatch, link=2, person=4, wait=8)
    now = most = 0

    async def answer(writer: asyncio.StreamWriter) -> None:
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.05)
        now -= 1
        writer.write(http_answer(b"[]"))

    hostile.answers["/api/v1/workspaces"] = answer
    url = f"{linked}/workspaces"
    answers = await asyncio.gather(*(world.editor.client.get(url) for _ in range(15)))
    assert {answer.status_code for answer in answers} == {200}
    assert most == 2


async def test_a_server_that_hangs_leaves_room_for_the_others(
    world: World, hostile: Hostile, linked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _slots(monkeypatch, link=2, person=4, wait=0.5)
    release = asyncio.Event()

    async def hang(writer: asyncio.StreamWriter) -> None:
        await release.wait()
        writer.write(http_answer(b"[]"))

    hostile.answers["/api/v1/workspaces"] = hang
    editor = world.editor.client
    async with hostile_server() as healthy:
        healthy.json("/api/v1/workspaces", [])
        other = f"/linked-servers/{await link_hostile(world.editor, healthy)}/workspaces"
        waiting = [asyncio.create_task(editor.get(f"{linked}/workspaces")) for _ in range(3)]
        done, waiting = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
        # The third found no room there in time.
        assert [task.result().status_code for task in done] == [429]
        assert (await editor.get(other)).status_code == 200
        release.set()
        assert [(await task).status_code for task in waiting] == [200, 200]
    assert (await editor.get(f"{linked}/workspaces")).status_code == 200


# --- Pages --------------------------------------------------------------------


def _doc(*nodes: object) -> dict:
    return {"type": "doc", "content": list(nodes)}


def _shown(*nodes: object) -> list:
    document = safe_document(_doc(*nodes), SERVER)
    assert document is not None
    return document["content"]


def _linked_text(href: object) -> dict:
    return {
        "type": "text", "text": "x", "marks": [{"type": "link", "attrs": {"href": href}}],
    }  # fmt: skip


@pytest.mark.parametrize(
    "href",
    [
        "javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "java\nscript:x",
        "data:text/html,x", "vbscript:x", "file:///etc/passwd", "/api/v1/auth/logout",
        "//evil.example", "https:/\\evil.example", "blob:https://a/b", None, 7, {"a": 1},
    ],
)  # fmt: skip
def test_an_address_that_could_run_is_not_a_link(href: object) -> None:
    assert _shown(_linked_text(href)) == [{"type": "text", "text": "x"}]
    assert _shown({"type": "bookmark", "attrs": {"url": href}}) == []
    assert _shown({"type": "button", "attrs": {"url": href, "label": "Go"}}) == []


def test_unknown_parts_and_attributes_are_left_out() -> None:
    shown = _shown(
        {"type": "htmlBlock", "attrs": {"html": "<script>1</script>"}},
        {"type": "paragraph", "attrs": {"onclick": "x()", "style": "position:fixed",
                                        "textColor": "red;background:url(//evil)"}},
        "text", None, 4, {"type": {"a": 1}}, {"type": ["x"]},
        {"type": "text", "text": {"a": 1}},
        {"type": "text", "text": "ok", "marks": "bold"},
        {"type": "text", "text": "ok", "marks": [{"type": "html"}, {"type": "bold"}, 3]},
    )  # fmt: skip
    assert shown == [
        {"type": "paragraph"},
        {"type": "text", "text": "ok"},
        {"type": "text", "text": "ok", "marks": [{"type": "bold"}]},
    ]


def test_pictures_come_from_that_server_through_this_one_or_not_at_all() -> None:
    here = f"/api/v1/linked-servers/{SERVER}/files/{FILE}"
    [inside, outside, video] = _shown(
        {"type": "image", "attrs": {"url": f"https://a.example/api/v1/attachments/{FILE}/content"}},
        {"type": "image", "attrs": {"url": "https://tracker.example/pixel.png"}},
        {"type": "video", "attrs": {"url": f"/api/v1/attachments/{FILE}/content", "name": "v"}},
    )
    assert inside["attrs"]["url"] == here
    assert outside["attrs"]["url"] == ""
    assert (video["type"], video["attrs"]["url"]) == ("file", here)


def test_a_document_without_end_is_cut() -> None:
    node: dict = {"type": "text", "text": "deep"}
    for _ in range(MAX_DEPTH * 3):
        node = {"type": "blockGroup", "content": [node]}
    assert "deep" not in json.dumps(_shown(node))
    for other in (None, [], "x", {"type": "page"}, {"content": []}):
        assert safe_document(other, SERVER) is None
