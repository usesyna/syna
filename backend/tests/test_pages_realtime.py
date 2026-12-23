"""Realtime collaboration: Yjs clients connected through the real WebSocket endpoint.

A uvicorn server runs the application on a local port inside the test event
loop; the clients are pycrdt documents that speak the y-websocket protocol.
"""

import asyncio
import contextlib
import json
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Self

import pytest
import uvicorn
from pycrdt import (
    Decoder,
    Doc,
    Map,
    XmlElement,
    XmlFragment,
    XmlText,
    YMessageType,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
    read_message,
    write_var_uint,
)
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from syna import cli, events
from syna.auth.principal import SESSION_COOKIE
from syna.config import get_settings
from syna.cross_site import origin_allowed
from syna.db import engine
from syna.events import Event
from syna.main import app
from syna.mcp import tools as mcp_tools
from syna.pages import document, realtime
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .conftest import PASSWORD, Actor, Api, World
from .database_support import create_database, create_row
from .mcp_support import connect as connect_mcp
from .mcp_support import ok
from .test_comments import threads
from .test_comments_anchor import anchor, anchored_thread
from .test_pages import create, revision_block, store_revision_blocks, write

QUERY_AWARENESS = 3


def stamped(actor: Actor, name: str) -> dict:
    """The awareness state of a client whose own state is only its cursor: the server adds who."""
    color = realtime.COLORS[actor.id.int % len(realtime.COLORS)]
    return {"user": {"id": str(actor.id), "name": name, "color": color}}


async def eventually(condition: Callable[[], bool]) -> None:
    """Wait until the condition holds; fail the test when it does not within five seconds."""
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("The condition did not become true in time")


class Server:
    """The API on a local port. `restart` stops it and starts a new one."""

    def __init__(self) -> None:
        self.url = ""
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="error")
        self._server = uvicorn.Server(config)
        self._task = asyncio.create_task(self._server.serve())
        await eventually(lambda: self._server.started)
        port = self._server.servers[0].sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}/api/v1/realtime/pages"

    async def stop(self) -> None:
        assert self._server is not None
        assert self._task is not None
        self._server.should_exit = True
        await self._task

    async def restart(self) -> None:
        await self.stop()
        # Nothing of the old process survives but the database.
        assert rooms.open_pages == set()
        await self.start()


@pytest.fixture
async def server(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Server]:
    # Fast enough for tests, slow enough to tell a debounced store from an immediate one.
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 0.2)
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 0.2)
    running = Server()
    await running.start()
    yield running
    await running.stop()
    await rooms.shutdown()


class Collaborator:
    """A Yjs client: a document kept in sync with the server over a WebSocket."""

    def __init__(self, socket: ClientConnection, doc: Doc | None = None) -> None:
        self.socket = socket
        self.doc = doc if doc is not None else Doc()
        self.synced = asyncio.Event()
        self.writable = None
        self.document_identity = None
        # Awareness states as last relayed by the server, this client's own included.
        self.awareness: dict[int, Any] = {}
        self._clock = 0
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def join(
        cls,
        server: Server,
        actor: Actor | None,
        page: dict | str,
        *,
        doc: Doc | None = None,
        **options: Any,
    ) -> Self:
        page_id = page if isinstance(page, str) else page["id"]
        headers = dict(options.pop("headers", {}))
        if actor is not None:
            headers["Cookie"] = f"{SESSION_COOKIE}={actor.client.cookies[SESSION_COOKIE]}"
        socket = await connect(f"{server.url}/{page_id}", additional_headers=headers, **options)
        client = cls(socket, doc)
        # A refused connection may already be closed: the test reads the close code.
        with contextlib.suppress(ConnectionClosed):
            await socket.send(create_sync_message(client.doc))
        return client

    async def _read(self) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for message in self.socket:
                if message[0] == YMessageType.SYNC:
                    reply = handle_sync_message(message[1:], self.doc)
                    if reply is not None:
                        await self.socket.send(reply)
                    if message[1] == YSyncMessageType.SYNC_STEP2:
                        self.synced.set()
                elif message in (realtime._READ_ONLY, realtime._WRITABLE):
                    self.writable = message == realtime._WRITABLE
                elif message.startswith(realtime._DOCUMENT_IDENTITY):
                    assert not self.synced.is_set()
                    self.document_identity = message[1:].decode()
                elif message[0] == YMessageType.AWARENESS:
                    decoder = Decoder(read_message(message[1:]))
                    for _ in range(decoder.read_var_uint()):
                        client_id, _clock = decoder.read_var_uint(), decoder.read_var_uint()
                        state = json.loads(decoder.read_var_string())
                        if state is None:
                            self.awareness.pop(client_id, None)
                        else:
                            self.awareness[client_id] = state

    @property
    def fragment(self) -> XmlFragment:
        return self.doc.get(document.FRAGMENT, type=XmlFragment)

    @property
    def text(self) -> str:
        return document.plain_text(self.doc)

    @property
    def others(self) -> dict[int, Any]:
        """Awareness states of the other clients."""
        return {
            client: state
            for client, state in self.awareness.items()
            if client != self.doc.client_id
        }

    async def edit(self, change: Callable[[Doc], None]) -> None:
        """Change the local document and send the update, as an editor does."""
        before = self.doc.get_state()
        change(self.doc)
        await self.socket.send(create_update_message(self.doc.get_update(before)))
        await self.delivered()

    async def delivered(self) -> None:
        """Wait until the server has handled, in order, everything this client sent.

        It also means that everything the server sent before has been received.
        """
        marker = uuid.uuid4().hex
        await self.announce({"marker": marker})
        own = self.doc.client_id
        await eventually(lambda: self.awareness.get(own, {}).get("marker") == marker)

    async def type(self, line: str) -> None:
        """Append a paragraph block, in the structure BlockNote writes."""

        def append(doc: Doc) -> None:
            with doc.transaction():
                if len(self.fragment.children) == 0:
                    self.fragment.children.append(XmlElement("blockGroup"))
                group = self.fragment.children[0]
                block = group.children.append(
                    XmlElement("blockContainer", {"id": str(uuid.uuid4())})
                )
                paragraph = block.children.append(XmlElement("paragraph"))
                paragraph.children.append(XmlText(line))

        await self.edit(append)

    async def announce(self, state: dict | None) -> None:
        """Send this client's awareness state (who and where they are)."""
        self._clock += 1
        body = json.dumps(state).encode()
        update = (
            write_var_uint(1)
            + write_var_uint(self.doc.client_id)
            + write_var_uint(self._clock)
            + write_var_uint(len(body))
            + body
        )
        await self.socket.send(create_awareness_message(update))

    async def closed(self) -> int:
        """Wait for the server to close the connection; returns the close code."""
        async with asyncio.timeout(5):
            await self._reader
            await self.socket.wait_closed()
        return self.socket.close_code

    async def leave(self) -> None:
        await self.socket.close()
        await self._reader


async def stored_text(actor: Actor, page: dict) -> str:
    return (await actor.client.get(f"/pages/{page['id']}/content")).json()["text"]


# --- Convergence ------------------------------------------------------------


async def test_two_editors_converge_and_the_server_derives_the_text(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    await alice.synced.wait()
    await bob.synced.wait()

    await alice.type("Hello from Alice")
    await eventually(lambda: bob.text == "Hello from Alice")
    await bob.type("Hello from Bob")
    await alice.type("Alice again")
    expected = {"Hello from Alice", "Hello from Bob", "Alice again"}
    await eventually(lambda: set(alice.text.splitlines()) == expected)
    await eventually(lambda: alice.text == bob.text)

    # The content endpoint reflects what editors typed, without waiting for the debounce.
    content = (await world.owner.client.get(f"/pages/{page['id']}/content")).json()
    assert content["text"] == alice.text
    assert content["version"] >= 1
    assert content["content"]["content"][0]["type"] == "blockGroup"
    # A client that joins later receives the whole document.
    carol = await Collaborator.join(server, world.owner, page)
    await carol.synced.wait()
    assert carol.text == alice.text
    for client in (alice, bob, carol):
        await client.leave()
    await eventually(lambda: rooms.open_pages == set())
    stored = (await world.owner.client.get(f"/pages/{page['id']}")).json()
    assert stored["updated_by_id"] in (str(world.editor.id), str(world.admin.id))


async def test_verification_resets_if_a_collaborator_edits_before_the_owner(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 30)
    client = world.owner.client
    policy = await client.patch(
        f"/projects/{world.general}", json={"verification_reset_on_edit": True}
    )
    assert policy.is_success, policy.text
    page = await create(world.owner, world.general, "Shared policy")
    path = f"/pages/{page['id']}"
    assert (await client.post(f"{path}/verification")).is_success
    collaborator = await Collaborator.join(server, world.editor, page)
    owner = await Collaborator.join(server, world.owner, page)
    try:
        await eventually(lambda: collaborator.synced.is_set() and owner.synced.is_set())
        await collaborator.type("A collaborator edits.")
        await owner.type("The owner edits last.")
        await rooms.flush(uuid.UUID(page["id"]))
        response = await client.get(path)
        assert response.json()["verification"]["state"] == "unverified"
    finally:
        await collaborator.leave()
        await owner.leave()


async def test_awareness_is_relayed_and_removed_when_a_client_leaves(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    await alice.synced.wait()
    await alice.announce({"user": {"name": "Alice", "color": "#ff0000"}})

    bob = await Collaborator.join(server, world.admin, page)
    await bob.announce({"user": {"name": "Bob"}})

    # Bob learns about Alice on arrival, Alice about Bob when he announces himself.
    await eventually(lambda: alice.doc.client_id in bob.others)
    # The server says who they are, whatever they announced.
    assert bob.others[alice.doc.client_id] == stamped(world.editor, "Editor")
    await eventually(lambda: alice.others == {bob.doc.client_id: stamped(world.admin, "Admin")})
    # Each client hears its own state back: the y-websocket provider takes a silent
    # connection for a dead one and reconnects.
    assert alice.awareness[alice.doc.client_id] == stamped(world.editor, "Editor")
    carol = await Collaborator.join(server, world.owner, page)
    await carol.socket.send(bytes([QUERY_AWARENESS]))
    await eventually(lambda: set(carol.others) == {alice.doc.client_id, bob.doc.client_id})
    await bob.leave()
    await eventually(lambda: alice.others == {} and set(carol.others) == {alice.doc.client_id})
    await alice.leave()
    await carol.leave()


async def test_a_client_cannot_speak_for_the_awareness_of_another_user(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    await alice.announce({"user": {"name": "Alice"}})
    await eventually(lambda: alice.doc.client_id in bob.others)

    async def forge(state: dict | None, clock: int) -> None:
        body = json.dumps(state).encode()
        update = (
            write_var_uint(1)
            + write_var_uint(alice.doc.client_id)
            + write_var_uint(clock)
            + write_var_uint(len(body))
            + body
        )
        await bob.socket.send(create_awareness_message(update))

    await forge({"user": {"name": "Not Alice"}}, clock=1000)
    await forge(None, clock=1001)
    await bob.delivered()

    # Neither the new state nor the removal of Alice's presence got through.
    assert bob.others[alice.doc.client_id] == stamped(world.editor, "Editor")
    carol = await Collaborator.join(server, world.owner, page)
    await carol.socket.send(bytes([QUERY_AWARENESS]))
    await eventually(
        lambda: carol.others.get(alice.doc.client_id) == stamped(world.editor, "Editor")
    )
    await carol.leave()
    await alice.leave()
    await bob.leave()


async def test_other_kinds_of_page_are_stored_and_synchronized_as_they_are(
    world: World, server: Server, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Board", kind="whiteboard")
    alice = await Collaborator.join(server, world.editor, board)
    bob = await Collaborator.join(server, world.admin, board)

    def draw(doc: Doc) -> None:
        doc.get("elements", type=Map)["rect-1"] = {"type": "rectangle", "x": 10}

    await alice.edit(draw)
    await eventually(lambda: "rect-1" in bob.doc.get("elements", type=Map))
    await alice.leave()
    await bob.leave()
    await eventually(lambda: rooms.open_pages == set())

    state = await db.scalar(select(Page.state).where(Page.id == uuid.UUID(board["id"])))
    assert document.load(state).get("elements", type=Map)["rect-1"]["x"] == 10
    assert await stored_text(world.editor, board) == ""


# --- Who can connect and write ----------------------------------------------


async def test_viewer_reads_live_but_cannot_write(world: World, server: Server) -> None:
    page = await create(world.owner, world.general, "Public", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    viewer = await Collaborator.join(server, world.viewer, page)
    await editor.type("From the editor")
    await eventually(lambda: viewer.text == "From the editor")

    await viewer.type("From the viewer")
    await viewer.announce({"user": {"name": "Viewer"}})

    # The server handled the update and dropped it, yet relays who the viewer is.
    await eventually(
        lambda: editor.others.get(viewer.doc.client_id) == stamped(world.viewer, "Viewer")
    )
    await editor.delivered()
    assert editor.text == "From the editor"
    await editor.type("More from the editor")
    await eventually(lambda: "More from the editor" in viewer.text)
    assert await stored_text(world.owner, page) == "From the editor\nMore from the editor"
    # Not even the state the viewer offers when synchronizing again is taken.
    await viewer.socket.send(create_sync_message(Doc()))
    await viewer.socket.send(create_update_message(viewer.doc.get_update()))
    await viewer.delivered()
    await editor.delivered()
    assert editor.text == "From the editor\nMore from the editor"
    assert "From the viewer" not in await stored_text(world.owner, page)
    await editor.leave()
    await viewer.leave()


async def test_connections_without_access_are_refused(world: World, server: Server) -> None:
    page = await create(world.owner, world.general, "Restricted", level_rank=20)
    secret = await create(world.owner, world.secret, "Plan", level_rank=0)
    trashed = await create(world.owner, world.general, "Gone", level_rank=0)
    await world.owner.client.delete(f"/pages/{trashed['id']}")

    refused = {
        "anonymous": await Collaborator.join(server, None, page),
        "invalid session": await Collaborator.join(
            server, None, page, headers={"Cookie": f"{SESSION_COOKIE}=forged"}
        ),
        "above clearance": await Collaborator.join(server, world.editor, page),
        "private project": await Collaborator.join(server, world.editor, secret),
        "other workspace": await Collaborator.join(server, world.outsider, page),
        "trashed": await Collaborator.join(server, world.owner, trashed),
        "unknown page": await Collaborator.join(server, world.owner, str(uuid.uuid4())),
    }

    codes = {reason: await client.closed() for reason, client in refused.items()}
    assert codes == {
        "anonymous": 4401,
        "invalid session": 4401,
        "above clearance": 4403,
        "private project": 4403,
        "other workspace": 4403,
        "trashed": 4403,
        "unknown page": 4403,
    }
    assert all(client.text == "" for client in refused.values())
    assert rooms.open_pages == set()


async def test_a_page_of_another_site_cannot_use_the_session_cookie(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Shared")

    with pytest.raises(InvalidStatus) as refused:
        await Collaborator.join(server, world.editor, page, origin="https://evil.example")

    assert refused.value.response.status_code == 403
    # The origin of the web application is accepted.
    client = await Collaborator.join(server, world.editor, page, origin="http://localhost:5180")
    await client.synced.wait()
    await client.leave()


async def test_sockets_accept_the_origins_that_writes_accept(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The web application served under a path: its origin is the scheme and host.
    monkeypatch.setattr(get_settings(), "public_base_url", "https://Syna.Example.com/app/")
    page = await create(world.editor, world.general, "Shared")

    client = await Collaborator.join(server, world.editor, page, origin="https://syna.example.com")
    await client.synced.wait()
    await client.leave()
    assert origin_allowed("https://syna.example.com", "api.internal:8000")


async def test_malformed_messages_close_the_connection_and_spare_the_document(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    await alice.type("Intact")
    mallory = await Collaborator.join(server, world.admin, page)
    await mallory.synced.wait()

    garbage = bytes([YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE, 3, 255, 255, 255])
    await mallory.socket.send(garbage)

    assert await mallory.closed() == 1007
    await alice.type("Still working")
    assert await stored_text(world.owner, page) == "Intact\nStill working"
    await alice.leave()


# --- Limits -----------------------------------------------------------------


async def send_line(client: Collaborator, line: str) -> None:
    """Append a paragraph and send the update without waiting for the server's answer."""
    before = client.doc.get_state()
    with client.doc.transaction():
        if len(client.fragment.children) == 0:
            client.fragment.children.append(XmlElement("blockGroup"))
        block = client.fragment.children[0].children.append(XmlElement("blockContainer"))
        block.children.append(XmlElement("paragraph")).children.append(XmlText(line))
    await client.socket.send(create_update_message(client.doc.get_update(before)))


async def test_an_oversized_update_is_refused_and_not_stored(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_update_bytes", 2000)
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    await alice.type("Small enough")

    await send_line(bob, "x" * 5000)

    assert await bob.closed() == 4413
    assert bob.socket.close_reason == "Update too large: the limit is 2000 bytes"
    await alice.type("Still working")
    assert alice.text == "Small enough\nStill working"
    assert await stored_text(world.owner, page) == "Small enough\nStill working"
    await alice.leave()


async def test_the_document_cannot_grow_past_its_limit(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_document_bytes", 3000)
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)

    # Each update is small; together they would grow the document without bound.
    with contextlib.suppress(ConnectionClosed):
        for index in range(10):
            await send_line(alice, f"{index} " + "y" * 900)
            await asyncio.sleep(0.02)

    assert await alice.closed() == 4413
    assert alice.socket.close_reason == "Document too large: the limit is 3000 bytes"
    await bob.delivered()
    assert 1 <= len(bob.text.splitlines()) < 10
    await eventually(lambda: rooms.open_pages == {uuid.UUID(page["id"])})
    await bob.leave()
    await eventually(lambda: rooms.open_pages == set())
    assert await stored_text(world.owner, page) == bob.text


async def test_a_connection_sending_too_many_messages_is_disconnected(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_messages_per_second", 5)
    page = await create(world.editor, world.general, "Shared")
    flooder = await Collaborator.join(server, world.editor, page)
    other = await Collaborator.join(server, world.admin, page)

    with contextlib.suppress(ConnectionClosed):
        for _ in range(40):
            await flooder.announce({"user": {"name": "Flood"}})

    assert await flooder.closed() == 4429
    assert flooder.socket.close_reason == "Too many messages"
    # Everyone else is unaffected, and the flooder may reconnect.
    await other.type("Calm")
    assert other.text == "Calm"
    await other.leave()


def awareness_message(client_id: int, clock: int, body: bytes) -> bytes:
    update = (
        write_var_uint(1)
        + write_var_uint(client_id)
        + write_var_uint(clock)
        + write_var_uint(len(body))
        + body
    )
    return create_awareness_message(update)


async def test_an_awareness_message_over_the_size_limit_is_refused(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_update_bytes", 2000)
    page = await create(world.editor, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    viewer = await Collaborator.join(server, world.viewer, page)
    await viewer.synced.wait()

    await viewer.announce({"cursor": "x" * 5000})

    assert await viewer.closed() == 4413
    assert viewer.socket.close_reason == "Update too large: the limit is 2000 bytes"
    await editor.delivered()
    assert editor.others == {}
    await editor.leave()


async def test_one_awareness_state_over_its_limit_is_refused(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_awareness_bytes", 1000)
    page = await create(world.editor, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    viewer = await Collaborator.join(server, world.viewer, page)
    await viewer.synced.wait()
    await viewer.announce({"cursor": "small"})
    await eventually(lambda: viewer.doc.client_id in editor.others)

    await viewer.announce({"cursor": "x" * 1500})

    assert await viewer.closed() == 4413
    assert viewer.socket.close_reason == "Awareness state too large: the limit is 1000 bytes"
    # Its earlier state goes with the connection.
    await eventually(lambda: editor.others == {})
    await editor.leave()


async def test_a_connection_announces_a_bounded_number_of_awareness_clients(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_awareness_clients", 2)
    page = await create(world.editor, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    viewer = await Collaborator.join(server, world.viewer, page)
    await viewer.synced.wait()
    room = next(iter(rooms._rooms.values()))

    # Announcing a client and removing it again does not free its place.
    with contextlib.suppress(ConnectionClosed):
        for client_id in (101, 102, 103):
            await viewer.socket.send(awareness_message(client_id, 1, b'{"cursor":1}'))
            await viewer.socket.send(awareness_message(client_id, 2, b"null"))

    assert await viewer.closed() == 4429
    assert viewer.socket.close_reason == "Too many awareness clients: the limit is 2"
    await editor.delivered()
    assert editor.others == {}
    # Nothing the connection announced stays in the room.
    kept = {editor.doc.client_id, room.awareness.client_id}
    await eventually(lambda: set(room.awareness.meta) <= kept)
    assert set(room.awareness.states) == {editor.doc.client_id}
    await editor.leave()


# --- Revocation -------------------------------------------------------------


async def test_suspended_member_is_disconnected(world: World, server: Server) -> None:
    page = await create(world.editor, world.general, "Shared")
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.synced.wait()

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )

    assert await editor.closed() == 4403
    # The others keep working, and the suspended member cannot come back.
    await admin.type("Still here")
    assert await stored_text(world.owner, page) == "Still here"
    assert await (await Collaborator.join(server, world.editor, page)).closed() == 4403
    await admin.leave()


async def test_raising_a_page_above_a_clearance_disconnects_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without the periodic check: the change made through the API triggers its own.
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    child = await create(world.editor, world.general, "Child", parent_id=page["id"])
    editor = await Collaborator.join(server, world.editor, child)
    admin = await Collaborator.join(server, world.admin, child)
    await editor.synced.wait()
    await admin.synced.wait()

    raised = await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 20})

    assert raised.json()["raised_descendants"] == 1
    assert await editor.closed() == 4403
    await admin.type("Restricted now")
    assert await stored_text(world.admin, child) == "Restricted now"
    await admin.leave()


async def test_a_revoked_member_is_cut_off_at_once_not_at_the_next_check(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without the periodic check: only the change itself can trigger the check.
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.synced.wait()
    await admin.synced.wait()

    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204
    # Sent right after: neither applied nor relayed. And nothing new reaches the removed member.
    await send_line(editor, "Written after the removal")
    await admin.type("Written by someone with access")

    assert await editor.closed() == 4403
    assert "removal" not in await stored_text(world.owner, page)
    assert admin.text == "Written by someone with access"
    assert "someone with access" not in editor.text
    assert "removal" not in admin.text
    await admin.leave()


async def test_access_revoked_while_a_connection_joins_is_checked_before_anything_flows(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without the periodic check: only the check after joining can catch it.
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    admin = await Collaborator.join(server, world.admin, page)
    await admin.type("Written before the removal")
    identify = rooms.identify

    async def removed_meanwhile(user_id: uuid.UUID) -> dict[str, Any] | None:
        # The first check passed; the removal commits before the connection is in the room.
        if user_id == world.editor.id:
            removed = await world.owner.client.delete(
                f"/workspaces/{world.acme}/members/{world.editor.id}"
            )
            assert removed.status_code == 204
        return await identify(user_id)

    monkeypatch.setattr(rooms, "identify", removed_meanwhile)
    editor = await Collaborator.join(server, world.editor, page)
    await send_line(editor, "Written after the removal")

    assert await editor.closed() == 4403
    assert "before the removal" not in editor.text
    assert not editor.synced.is_set()
    await admin.delivered()
    assert admin.text == "Written before the removal"
    assert "after the removal" not in await stored_text(world.owner, page)
    await admin.leave()


@pytest.mark.parametrize("access", ["kept", "removed"])
async def test_a_server_write_while_a_connection_joins_waits_for_its_access_check(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch, access: str
) -> None:
    """A rule or an agent writes while a connection is in its room and not checked again yet."""
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    admin = await Collaborator.join(server, world.admin, page)
    await admin.type("Typed live")
    text = "Typed live\nWritten by the server"
    authorize = realtime._authorize
    joining: str | None = None
    written = False

    async def write_before_the_check_after_joining(
        token: str | None, page_id: uuid.UUID
    ) -> tuple[uuid.UUID, bool]:
        nonlocal joining, written
        if token == joining and not written:
            written = True
            if access == "removed":
                removed = await world.owner.client.delete(
                    f"/workspaces/{world.acme}/members/{world.editor.id}"
                )
                assert removed.status_code == 204
            await write(world.admin, page, text)
        user_id, can_write = await authorize(token, page_id)
        if user_id == world.editor.id:
            joining = token
        return user_id, can_write

    monkeypatch.setattr(realtime, "_authorize", write_before_the_check_after_joining)
    editor = await Collaborator.join(server, world.editor, page)

    await eventually(lambda: admin.text == text)
    if access == "kept":
        await eventually(lambda: editor.text == text)
        await editor.leave()
    else:
        assert await editor.closed() == 4403
        assert editor.text == ""
        assert not editor.synced.is_set()
    assert written
    assert await stored_text(world.owner, page) == text
    await admin.leave()


async def test_the_recheck_after_a_change_waits_for_its_outer_commit_not_a_savepoint(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    rechecks: list[None] = []
    monkeypatch.setattr(realtime, "recheck_all_rooms", lambda: rechecks.append(None))
    removed = {"workspace_id": uuid.uuid4(), "target_id": uuid.uuid4(), "target_type": "user"}

    await events.emit(db, "member.remove", audit=False, **removed)
    # Another subscriber of the same change works in a savepoint, as indexing does.
    async with db.begin_nested():
        await db.execute(select(1))
    assert rechecks == []
    await db.commit()
    assert len(rechecks) == 1

    # A change that is rolled back checks nothing, and the next change gets its own check.
    await events.emit(db, "member.remove", audit=False, **removed)
    await db.rollback()
    assert len(rechecks) == 1
    await events.emit(db, "member.remove", audit=False, **removed)
    await db.commit()
    assert len(rechecks) == 2


async def test_a_demotion_to_viewer_makes_the_connection_read_only_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.owner, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.type("As an editor")
    await eventually(lambda: admin.text == "As an editor")

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    await send_line(editor, "As a viewer")
    await admin.delivered()
    await editor.delivered()

    assert admin.text == "As an editor"
    assert await stored_text(world.owner, page) == "As an editor"
    await editor.leave()
    await admin.leave()


async def test_locking_a_page_stops_every_editor_until_it_is_unlocked(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.owner, world.general, "Finished", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.type("Final")
    await eventually(lambda: admin.text == "Final")

    url = f"/pages/{page['id']}/lock"
    locked = await world.editor.client.put(url, json={"locked": True})
    assert locked.status_code == 200
    assert locked.json()["locked_at"]
    await send_line(editor, "Too late")
    await admin.delivered()
    await editor.delivered()
    assert admin.text == "Final"
    assert await stored_text(world.owner, page) == "Final"
    await editor.leave()

    assert (await world.admin.client.put(url, json={"locked": False})).status_code == 200
    again = await Collaborator.join(server, world.editor, page)
    await send_line(again, "Reopened")
    await eventually(lambda: "Reopened" in admin.text)
    await again.leave()
    await admin.leave()


async def test_a_project_role_downgrade_makes_the_connection_read_only_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    members = f"/projects/{world.general}/members"
    added = await world.owner.client.post(
        members, json={"user_id": str(world.editor.id), "role": "editor"}
    )
    assert added.status_code == 201, added.text
    page = await create(world.owner, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.type("As an editor")
    await eventually(lambda: admin.text == "As an editor")

    changed = await world.owner.client.patch(
        f"{members}/{world.editor.id}", json={"role": "viewer"}
    )
    assert changed.status_code == 200, changed.text
    await send_line(editor, "As a project viewer")
    await admin.delivered()
    await editor.delivered()

    assert admin.text == "As an editor"
    assert await stored_text(world.owner, page) == "As an editor"
    await editor.leave()
    await admin.leave()


async def end_other_session(actor: Actor, how: str) -> None:
    """End the sessions of ``actor`` other than the one of its client, in one of the ways."""
    if how == "one":
        listed = (await actor.client.get("/auth/sessions")).json()
        other = next(entry["id"] for entry in listed if not entry["current"])
        response = await actor.client.delete(f"/auth/sessions/{other}")
    elif how == "others":
        response = await actor.client.delete("/auth/sessions")
    else:
        response = await actor.client.post(
            "/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "another-horse-battery"},
        )
    assert response.status_code == 204, response.text


@pytest.mark.parametrize("how", ["one", "others", "password"])
async def test_ending_a_session_closes_its_connections_at_once(
    world: World, server: Server, api: Api, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    phone = Actor(api.client(), world.editor.id, world.editor.email)
    signed_in = await phone.client.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert signed_in.status_code == 200, signed_in.text
    lost = await Collaborator.join(server, phone, page)
    kept = await Collaborator.join(server, world.editor, page)
    await lost.synced.wait()
    await kept.synced.wait()

    await end_other_session(world.editor, how)
    await send_line(lost, "From the lost device")

    assert await lost.closed() == 4401
    await kept.type("From the laptop")
    assert await stored_text(world.owner, page) == "From the laptop"
    await kept.leave()


async def test_a_lower_clearance_and_a_private_project_close_the_connection_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.owner, world.general, "Internal", level_rank=10)
    editor = await Collaborator.join(server, world.editor, page)
    await editor.synced.wait()

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )

    assert await editor.closed() == 4403

    other = await create(world.owner, world.general, "Team page", level_rank=0)
    member = await Collaborator.join(server, world.admin, other)
    await member.synced.wait()
    changed = await world.owner.client.patch(
        f"/projects/{world.general}", json={"visibility": "private"}
    )
    assert changed.status_code == 200, changed.text
    # An admin keeps access to private projects.
    await member.type("Still here")
    assert await stored_text(world.owner, other) == "Still here"
    await member.leave()


async def test_trashing_a_page_disconnects_everyone(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.editor, world.general, "Shared")
    editor = await Collaborator.join(server, world.editor, page)
    await editor.type("Last words")

    assert (await world.admin.client.delete(f"/pages/{page['id']}")).status_code == 204

    assert await editor.closed() == 4403
    await eventually(lambda: rooms.open_pages == set())
    # What was typed before is in the trash with the page.
    assert await stored_text(world.admin, page) == "Last words"


async def test_signing_out_ends_the_session_and_a_demotion_makes_it_read_only(
    world: World, server: Server
) -> None:
    page = await create(world.owner, world.general, "Shared", level_rank=0)
    editor = await Collaborator.join(server, world.editor, page)
    admin = await Collaborator.join(server, world.admin, page)
    await editor.type("As an editor")
    await eventually(lambda: admin.text == "As an editor")

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    # Longer than the interval between two checks of the access.
    await asyncio.sleep(0.6)
    await editor.type("As a viewer")
    await admin.delivered()
    assert admin.text == "As an editor"

    assert (await world.admin.client.post("/auth/logout")).status_code == 204
    assert await admin.closed() == 4401
    await editor.leave()


# --- Persistence ------------------------------------------------------------


async def test_edits_are_stored_after_a_pause_while_clients_stay_connected(
    world: World, server: Server, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Shared")
    page_id = uuid.UUID(page["id"])
    received: list[Event] = []

    async def on_content(session: AsyncSession, event: Event) -> None:
        received.append(event)

    events.subscribe(on_content, actions={"page.change_content"})
    try:
        alice = await Collaborator.join(server, world.editor, page)
        for word in ("one", "two", "three"):
            await alice.type(word)

        async def stored() -> tuple[int, str]:
            row = await db.execute(
                select(Page.version, Page.content_text).where(Page.id == page_id)
            )
            await db.rollback()
            return tuple(row.one())

        # Nothing is written while typing, then everything in one store.
        assert await stored() == (0, "")
        await eventually(lambda: len(received) == 1)
        # The event is emitted inside the transaction: wait for the commit.
        for _ in range(500):
            if await stored() == (1, "one\ntwo\nthree"):
                break
            await asyncio.sleep(0.01)
        assert await stored() == (1, "one\ntwo\nthree")
        await alice.leave()
    finally:
        events.unsubscribe(on_content)

    event = received[0]
    assert (event.action, event.target_id, event.actor_user_id) == (
        "page.change_content",
        page["id"],
        world.editor.id,
    )
    assert event.payload == {"text": "one\ntwo\nthree", "text_changed": True, "version": 1}
    # Leaving with nothing new to store does not create a version.
    await eventually(lambda: rooms.open_pages == set())
    assert await stored() == (1, "one\ntwo\nthree")


async def test_continuous_typing_is_stored_at_least_every_maximum_wait(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 0.3)
    monkeypatch.setattr(realtime, "SAVE_MAX_WAIT_SECONDS", 0.5)
    page = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, page)

    # Never pausing as long as the debounce: only the maximum wait can store.
    for index in range(12):
        await alice.type(f"line {index}")
        await asyncio.sleep(0.1)

    assert (await world.editor.client.get(f"/pages/{page['id']}")).json()["version"] >= 1
    await alice.leave()


async def test_documents_survive_a_server_restart(world: World, server: Server) -> None:
    page = await create(world.editor, world.general, "Durable")
    alice = await Collaborator.join(server, world.editor, page)
    # The server has the update and has not stored it yet.
    await alice.type("Written before the restart")

    await server.restart()

    assert await alice.closed() == 1012
    bob = await Collaborator.join(server, world.admin, page)
    await bob.synced.wait()
    assert bob.text == "Written before the restart"
    # A client that kept its own copy synchronizes again without duplicating anything.
    alice_again = await Collaborator.join(server, world.editor, page)
    alice_again.doc.apply_update(alice.doc.get_update())
    await alice_again.type("Written after")
    await eventually(lambda: bob.text == "Written before the restart\nWritten after")
    await bob.leave()
    await alice_again.leave()


# --- Server-side changes reach connected clients ----------------------------


async def test_restoring_a_revision_is_seen_by_connected_clients(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Spec")
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    await alice.type("Approved text")
    await eventually(lambda: bob.text == "Approved text")
    saved = await world.editor.client.post(f"/pages/{page['id']}/revisions", json={"label": "v1"})
    assert saved.status_code == 201
    await bob.type("A change nobody wanted")
    await eventually(lambda: "nobody wanted" in alice.text)

    restored = await world.admin.client.post(
        f"/pages/{page['id']}/revisions/{saved.json()['id']}/restore"
    )

    assert restored.status_code == 201, restored.text
    await eventually(lambda: alice.text == "Approved text" and bob.text == "Approved text")
    assert await stored_text(world.owner, page) == "Approved text"
    revisions = (await world.owner.client.get(f"/pages/{page['id']}/revisions")).json()
    assert [revision["kind"] for revision in revisions] == ["restore", "auto", "manual"]
    replaced = await world.owner.client.get(f"/pages/{page['id']}/revisions/{revisions[1]['id']}")
    assert replaced.json()["text"] == "Approved text\nA change nobody wanted"
    # Editing goes on from the restored content.
    await alice.type("And beyond")
    await eventually(lambda: bob.text == "Approved text\nAnd beyond")
    await alice.leave()
    await bob.leave()


async def test_block_restore_keeps_live_children_with_anchors_and_offline_edits(
    world: World, server: Server, db: AsyncSession
) -> None:
    page = await create(world.owner, world.general, "Plan")
    url = f"/pages/{page['id']}"
    owner = world.owner.client
    launch = revision_block("launch", "Launch", kind="heading", level=1)
    budget = revision_block("budget", "Budget", kind="heading", level=1)
    parent = revision_block("parent", "Saved heading", kind="heading")
    await store_revision_blocks(db, world.owner, page, launch, parent, budget)
    saved = (await owner.post(f"{url}/revisions", json={})).json()

    changed = revision_block("parent", "Converted paragraph")
    changed["content"].append(
        {"type": "blockGroup", "content": [revision_block("child", "Keep this child")]}
    )
    await store_revision_blocks(db, world.owner, page, launch, changed, budget)
    offline = await Collaborator.join(server, world.editor, page)
    try:
        await eventually(
            lambda: offline.text == "Launch\nConverted paragraph\nKeep this child\nBudget"
        )
        thread_id = await anchored_thread(world.editor, page["id"], "Keep")
        await anchor(world.editor, thread_id, block="child", start=0, end=4)
        await offline.delivered()
    finally:
        await offline.leave()

    before = offline.doc.get_state()
    child = next(
        block
        for _, _, block in document.block_containers(offline.fragment)
        if block.attributes.get("id") == "child"
    )
    child_text = child.children[0].children[0]
    assert isinstance(child_text, XmlText)
    child_text.insert(len(child_text), " with offline edits")
    pending_update = offline.doc.get_update(before)

    comparison = await owner.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    result = comparison.json()
    target = next(row for row in result["rows"] if row["id"] == "parent")
    assert target["can_restore"]
    restored = await owner.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "parent", "base_version": result["current_version"]},
    )
    assert restored.status_code == 204, restored.text

    reconnected = await Collaborator.join(server, world.editor, page)
    try:
        await eventually(
            lambda: reconnected.text == "Launch\nSaved heading\nKeep this child\nBudget"
        )
        await reconnected.edit(lambda doc: doc.apply_update(pending_update))
        await rooms.flush(uuid.UUID(page["id"]))
        content = (await owner.get(f"{url}/content")).json()
        assert (
            content["text"] == "Launch\nSaved heading\nKeep this child with offline edits\nBudget"
        )
        [thread] = (await threads(world.editor, page["id"]))["items"]
        assert thread["id"] == thread_id
        assert not thread["detached"]
        comparison = await owner.get(
            f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
        )
        target = next(row for row in comparison.json()["rows"] if row["id"] == "parent")
        assert target["kind"] == "same"
        assert not target["can_restore"]
    finally:
        await reconnected.leave()


@pytest.mark.parametrize("selective", [False, True])
async def test_failed_restore_is_never_published_or_retried_after_a_downgrade(
    world: World,
    server: Server,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    selective: bool,
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=30)
    url = f"/pages/{page['id']}"
    owner = world.owner.client
    await store_revision_blocks(db, world.owner, page, revision_block("plan", "Restricted text"))
    saved = (await owner.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.owner, page, revision_block("plan", "Current text"))
    editor = await Collaborator.join(server, world.owner, page)
    await eventually(lambda: editor.text == "Current text")
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 120)
    store = realtime.service.store_content
    attempts = 0

    async def fail_first_restore(*args, **kwargs):
        nonlocal attempts
        version = await store(*args, **kwargs)
        if kwargs.get("restored_from_id") is not None:
            attempts += 1
            if attempts == 1:
                raise OSError("Restore transaction failed")
        return version

    monkeypatch.setattr(realtime.service, "store_content", fail_first_restore)
    action = "restore-block" if selective else "restore"
    restore = f"{url}/revisions/{saved['id']}/{action}"
    payload = {"block_id": "plan", "base_version": 2} if selective else None
    try:
        with pytest.raises(OSError, match="Restore transaction failed"):
            await owner.post(restore, json=payload)
        await editor.delivered()
        after_failure = editor.text

        lowered = await owner.put(f"{url}/level", json={"level_rank": 0, "confirm_lowering": True})
        assert lowered.status_code == 200, lowered.text
        await rooms.flush(uuid.UUID(page["id"]))
        assert await stored_text(world.viewer, page) == "Current text"
        assert after_failure == "Current text"
        assert attempts == 1
        assert [r["kind"] for r in (await owner.get(f"{url}/revisions")).json()] == ["manual"]
    finally:
        await editor.leave()


async def test_comparison_uses_checkpoint_for_a_batch_with_multiple_editors(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 120)
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    owner = world.owner.client
    await write(world.owner, page, "Draft")
    original = (await owner.post(f"{url}/revisions", json={})).json()
    alice = await Collaborator.join(server, world.editor, page)
    bob = await Collaborator.join(server, world.admin, page)
    try:
        await eventually(lambda: alice.text == bob.text == "Draft")
        await alice.type("One contribution")
        await bob.type("Another contribution")
        checkpoint = (await owner.post(f"{url}/revisions", json={"label": "Review"})).json()
        comparison = await owner.get(
            f"{url}/revision-comparison",
            params={"from_revision_id": original["id"], "to_revision_id": checkpoint["id"]},
        )
        assert comparison.status_code == 200, comparison.text
        additions = [row for row in comparison.json()["rows"] if row["kind"] == "added"]
        assert len(additions) == 2
        assert all(
            row["author"]["name"] is None and row["author"]["agent"] is None for row in additions
        )
    finally:
        await alice.leave()
        await bob.leave()


@pytest.mark.parametrize("room_open", [True, False])
async def test_mcp_file_survives_a_warm_row_client_reconnecting(
    api: Api, world: World, server: Server, db: AsyncSession, room_open: bool
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    row = await create_row(world.editor, database, "Release notes")
    page_id = uuid.UUID(row["id"])
    url = f"/pages/{page_id}"
    browser = world.editor.client
    _, token = await api.token(world.editor)

    warm = await Collaborator.join(server, world.editor, f"{page_id}?identity=1")
    await warm.synced.wait()
    await warm.edit(lambda doc: document.append_content(doc, document.from_text("\n")))
    await rooms.flush(page_id)
    first_group = warm.fragment.children[0]
    identity = warm.document_identity
    if not room_open:
        await warm.leave()
        await eventually(lambda: page_id not in rooms.open_pages)

    try:
        async with asyncio.timeout(20), connect_mcp(token["token"]) as client:
            upload = await ok(
                client,
                "upload_file",
                page_id=row["id"],
                filename="release-notes.txt",
                content_base64="U2hpcCBvbiBGcmlkYXku",
            )
        block_id = upload.data["block_id"]
        [revision] = (await browser.get(f"{url}/revisions")).json()
        detail = (await browser.get(f"{url}/revisions/{revision['id']}")).json()
        assert any(
            node.get("attrs", {}).get("id") == block_id
            for node in document.nodes(detail["content"])
        )
        if room_open:
            await eventually(lambda: len(first_group.children) == 2)
    finally:
        if room_open:
            await warm.leave()

    reconnected = await Collaborator.join(
        server, world.editor, f"{page_id}?identity=1", doc=warm.doc
    )
    try:
        await reconnected.synced.wait()
        assert reconnected.document_identity == identity == "shared"
        # The cached editor's existing root owns the newly inserted block.
        assert len(reconnected.fragment.children) == 1
        assert first_group.children[1].attributes["id"] == block_id
        await reconnected.delivered()
        await rooms.flush(page_id)
        state = await db.scalar(select(Page.state).where(Page.id == page_id))
        [file] = [
            node
            for node in document.nodes(document.to_json(document.load(state)))
            if node["type"] == "file"
        ]
        assert file["attrs"]["url"] == upload.data["url"]
    finally:
        await reconnected.leave()


async def test_recovery_restores_the_latest_revision_and_skips_pages_with_its_blocks(
    api: Api, world: World, server: Server, db: AsyncSession
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    lost = await create_row(world.editor, database, "Lost content")
    intact = await create_row(world.editor, database, "Intact content")
    for row in (lost, intact):
        await write(world.editor, row, "Older revision")
        url = f"/pages/{row['id']}/revisions"
        assert (await world.editor.client.post(url, json={})).status_code == 201
        await write(world.editor, row, "Latest revision")
        assert (await world.editor.client.post(url, json={})).status_code == 201

    lost_id = uuid.UUID(lost["id"])
    intact_id = uuid.UUID(intact["id"])
    warm = await Collaborator.join(server, world.editor, f"{lost_id}?identity=1")
    try:
        await eventually(lambda: warm.text == "Latest revision")
        latest, _ = (await world.editor.client.get(f"/pages/{lost_id}/revisions")).json()
        await warm.edit(lambda doc: document.replace_content(doc, document.from_text("")))
        await rooms.flush(lost_id)
        original_state = await db.scalar(select(Page.state).where(Page.id == lost_id))

        args = [
            "pages",
            "restore-latest-revision",
            "--page",
            str(lost_id),
            "--page",
            str(intact_id),
        ]
        preview = cli._command(cli._parser().parse_args([*args, "--dry-run"]))
        report = await preview(db)
        assert f"{lost_id}: would restore revision {latest['id']}" in report
        assert f"{intact_id}: skipped. The page already contains" in report
        assert await db.scalar(select(Page.state).where(Page.id == lost_id)) == original_state
        assert warm.text == ""

        async with asyncio.timeout(20):
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                "import sys; from syna.cli import main; sys.exit(main())",
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
        assert process.returncode == 0, stderr.decode()
        report = stdout.decode()
        assert f"{lost_id}: restored the latest revision" in report
        assert f"{intact_id}: skipped. The page already contains" in report
        await eventually(lambda: warm.text == "Latest revision")
        assert warm.document_identity == "shared"
        assert await stored_text(world.editor, lost) == "Latest revision"
        restored = (await world.editor.client.get(f"/pages/{lost_id}/revisions")).json()[0]
        assert (restored["kind"], restored["restored_from_id"]) == ("restore", latest["id"])
        audit = await api.audit(world.owner, world.acme, action="page_revision.create")
        [by_cli] = [event for event in audit if event["metadata"].get("via") == "cli"]
        assert by_cli["actor"] is None

        await warm.type("Later edit")
        await rooms.flush(lost_id)
        recover = cli._command(cli._parser().parse_args(args))
        assert (await recover(db)).count("skipped. The page already contains") == 2
        assert await stored_text(world.editor, lost) == "Latest revision\nLater edit"
    finally:
        await warm.leave()


async def test_mcp_revision_excludes_a_later_browser_edit_by_the_same_person(
    api: Api, world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await create(world.editor, world.general, "Plan")
    page_id = uuid.UUID(page["id"])
    url = f"/pages/{page_id}"
    browser = world.editor.client
    await write(world.editor, page, "Draft")
    collaborator = await Collaborator.join(server, world.editor, page)
    _, token = await api.token(world.editor)
    room_write = mcp_tools._room_write
    checkpoints = []

    async def edit_after_commit(*args, **kwargs):
        result = await room_write(*args, **kwargs)
        checkpoint = await browser.post(f"{url}/revisions", json={"label": "After agent edit"})
        assert checkpoint.status_code == 201, checkpoint.text
        checkpoints.append(checkpoint.json())
        await collaborator.type("Browser edit")
        await rooms.flush(page_id)
        return result

    monkeypatch.setattr(mcp_tools, "_room_write", edit_after_commit)
    try:
        await eventually(lambda: collaborator.text == "Draft")
        async with asyncio.timeout(20), connect_mcp(token["token"]) as client:
            await ok(client, "update_page", id=page["id"], markdown="Agent edit", mode="append")

        [after_agent] = checkpoints
        after_browser = await browser.post(f"{url}/revisions", json={"label": "After browser edit"})
        assert after_browser.status_code == 201, after_browser.text
        comparison = await browser.get(
            f"{url}/revision-comparison",
            params={
                "from_revision_id": after_agent["id"],
                "to_revision_id": after_browser.json()["id"],
            },
        )
        assert comparison.status_code == 200, comparison.text
        [addition] = [row for row in comparison.json()["rows"] if row["kind"] != "same"]
        assert addition["after"]["text"] == "Browser edit"
        assert addition["author"]["name"] == "Editor"
        assert addition["author"]["agent"] is None

        listed = (await browser.get(f"{url}/revisions")).json()
        [agent] = [revision for revision in listed if revision["agent"] == "mcp"]
        detail = await browser.get(f"{url}/revisions/{agent['id']}")
        assert detail.json()["text"] == "Draft\nAgent edit"
    finally:
        await collaborator.leave()


async def test_http_writes_reach_connected_clients_and_conflict_with_their_edits(
    world: World, server: Server
) -> None:
    page = await create(world.editor, world.general, "Notes")
    alice = await Collaborator.join(server, world.editor, page)
    await alice.type("Typed live")
    read = (await world.admin.client.get(f"/pages/{page['id']}/content")).json()
    assert read["text"] == "Typed live"

    # Alice keeps typing after the other client read the page: its write would overwrite her.
    await alice.type("Typed after the read")
    stale = await world.admin.client.put(
        f"/pages/{page['id']}/content",
        json={"base_version": read["version"], "text": "From an agent"},
    )
    assert stale.status_code == 409
    assert alice.text == "Typed live\nTyped after the read"

    written = await write(world.admin, page, "From an agent\nSecond line")

    assert written["text"] == "From an agent\nSecond line"
    await eventually(lambda: alice.text == "From an agent\nSecond line")
    await alice.leave()


async def waiting_for_locks(count: int) -> None:
    """Wait (up to 5 seconds) until ``count`` transactions of the test database wait for a lock."""
    deadline = asyncio.get_running_loop().time() + 5
    async with engine.connect() as conn:
        while asyncio.get_running_loop().time() < deadline:
            waiting = await conn.scalar(
                text(
                    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
                    "WHERE NOT l.granted AND a.datname = current_database()"
                )
            )
            await conn.rollback()
            if waiting >= count:
                return
            await asyncio.sleep(0.01)
    raise AssertionError(f"{count} transactions never waited for a lock")


async def test_two_processes_replacing_from_the_same_version_conflict(
    world: World, db: AsyncSession
) -> None:
    """Two API processes (two managers) replace a page from the version both read.

    The test holds the row of the page so that both writes start and wait; once it is
    released, exactly one of them may store its replacement.
    """
    page = await create(world.editor, world.general, "Plan")
    page_id = uuid.UUID(page["id"])
    version = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()["version"]

    def replace(text: str):
        def change(doc) -> bool:
            document.replace_content(doc, document.from_text(text))
            return True

        return change

    await db.execute(select(Page.id).where(Page.id == page_id).with_for_update())
    writes = [
        asyncio.create_task(
            realtime.RoomManager().write(page_id, replace(text), base_version=version)
        )
        for text in ("First", "Second")
    ]
    await waiting_for_locks(2)
    await db.commit()
    outcomes = await asyncio.gather(*writes, return_exceptions=True)

    stored = [outcome for outcome in outcomes if isinstance(outcome, int)]
    conflicts = [o for o in outcomes if isinstance(o, realtime.VersionConflict)]
    assert (stored, len(conflicts)) == ([version + 1], 1), outcomes
    text = await db.scalar(select(Page.content_text).where(Page.id == page_id))
    assert text in {"First", "Second"}


# --- Several processes ------------------------------------------------------


def appended(text: str) -> Callable[[Doc], bool]:
    def add(doc: Doc) -> bool:
        document.append_content(doc, document.from_text(text))
        return True

    return add


async def test_a_state_stored_elsewhere_reaches_a_reader_only_once_access_is_checked_again(
    world: World, server: Server, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process raises the page out of the editor's reach, then writes into it."""
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.owner, world.general, "Shared", level_rank=0)
    page_id = uuid.UUID(page["id"])
    editor = await Collaborator.join(server, world.editor, page)
    await editor.synced.wait()

    # Committed by the other process, which has no room of this page to check.
    await db.execute(update(Page).where(Page.id == page_id).values(level_rank=20))
    await db.commit()
    await realtime.RoomManager().write(page_id, appended("Confidential figures"))

    assert await editor.closed() == 4403
    assert "Confidential" not in editor.text


async def test_a_change_of_access_made_elsewhere_reaches_the_rooms_here(
    world: World, server: Server, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    raised = await create(world.owner, world.general, "Raised", level_rank=0)
    internal = await create(world.owner, world.general, "Internal", level_rank=10)
    on_raised = await Collaborator.join(server, world.editor, raised)
    on_internal = await Collaborator.join(server, world.editor, internal)
    await on_raised.synced.wait()
    await on_internal.synced.wait()

    # A page raised by another process: its manager has no room of it, ours is told.
    await db.execute(update(Page).where(Page.id == uuid.UUID(raised["id"])).values(level_rank=20))
    await db.commit()
    realtime.RoomManager().recheck([uuid.UUID(raised["id"])])
    assert await on_raised.closed() == 4403

    # A clearance lowered through another process: none of the rooms here is reached directly.
    monkeypatch.setattr(realtime, "_managers", [])
    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )
    assert lowered.status_code == 200, lowered.text
    assert await on_internal.closed() == 4403


async def test_what_another_process_stored_counts_toward_the_limit_of_the_room_here(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_document_bytes", 4000)
    page = await create(world.owner, world.general, "Shared")
    page_id = uuid.UUID(page["id"])

    # The page is open here, its room still small, while another process fills it.
    async with rooms.open(page_id):
        await realtime.RoomManager().write(page_id, appended("x" * 2500))
        with pytest.raises(realtime.DocumentTooLarge):
            await rooms.write(page_id, appended("y" * 2000))

    state = await db.scalar(select(Page.state).where(Page.id == page_id))
    assert len(state) <= 4000


async def test_edits_here_that_overflow_with_what_another_process_stored_are_not_kept(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_document_bytes", 4000)
    page = await create(world.owner, world.general, "Shared")
    page_id = uuid.UUID(page["id"])

    async with rooms.open(page_id) as room:
        # An edit not stored yet here, while another process fills the stored document.
        room.apply_measured(appended("y" * 2000))
        room.dirty = True
        await realtime.RoomManager().write(page_id, appended("x" * 2500))
        await rooms.pull(page_id)

        # Neither applied nor sent here: the room is dropped with what it could not store.
        assert "x" * 2500 not in document.plain_text(room.doc)
        assert page_id not in rooms.open_pages

    state = await db.scalar(select(Page.state).where(Page.id == page_id))
    assert len(state) <= 4000
    assert document.plain_text(document.load(state)) == "x" * 2500


async def test_private_page_disconnects_existing_admin(
    world: World, server: Server, monkeypatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create(world.owner, world.general, "Notes")
    admin = await Collaborator.join(server, world.admin, page)
    await admin.synced.wait()
    response = await world.owner.client.put(
        f"/pages/{page['id']}/privacy", json={"mode": "author", "confirm": True}
    )
    assert response.status_code == 200, response.text
    assert await admin.closed() == 4403
    assert await (await Collaborator.join(server, world.editor, page)).closed() == 4403


async def test_frames_recheck_access_with_a_delayed_privacy_listener(world, server, monkeypatch):
    from .test_private_pages import change

    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    monkeypatch.setattr(realtime.RoomManager, "recheck_all", lambda self: None)
    page = await create(world.owner, world.general, "Shared")
    peer = await Collaborator.join(server, world.admin, page)
    author = await Collaborator.join(server, world.owner, page)
    await peer.delivered()
    await author.delivered()
    await change(world.owner, page, "author")
    await author.type("Current private text")
    assert await peer.closed() == 4403
    assert "Current private text" not in peer.text
    await author.leave()


async def test_get_page_keeps_reference_formatting_after_editor_sync(
    world: World, api: Api, server: Server
) -> None:
    target = await create(world.editor, world.general, "Handbook")
    uri = f"syna://page/{target['id']}"
    _, token = await api.token(world.editor)
    async with connect_mcp(token["token"]) as client:
        created = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Index",
            markdown=f"[**see**]({uri})",
        )
        host = created.data["page"]
        peer = await Collaborator.join(server, world.editor, host)
        try:
            await peer.synced.wait()
            await peer.type("Edited")
        finally:
            await peer.leave()
        await eventually(lambda: uuid.UUID(host["id"]) not in rooms.open_pages)
        reread = await ok(client, "get_page", id=host["id"])
        assert reread.data["markdown"] == f"**[Handbook]({uri})**\n\nEdited"


async def test_sync_omits_a_private_page_mention(world, server):
    from .test_page_memory import settle

    target = await create(world.editor, world.general, "Draft", private=True)
    host = await create(world.editor, world.general, "Handbook")
    await settle(host["id"], ["Shared text", ("mention", target["id"])])
    endpoint = host["id"] + "?capability=1&identity=1"
    author = await Collaborator.join(server, world.editor, endpoint)
    await author.delivered()
    assert author.writable is True
    assert author.document_identity == "shared"
    await author.leave()
    peer = await Collaborator.join(server, world.admin, endpoint)
    await peer.delivered()
    assert peer.writable is False
    assert "Shared text" in peer.text
    assert target["id"].encode() not in peer.doc.get_update()
    await peer.leave()
    reconnected = await Collaborator.join(server, world.admin, endpoint)
    await reconnected.delivered()
    assert peer.document_identity
    assert peer.document_identity != "shared"
    assert reconnected.document_identity
    assert reconnected.document_identity != peer.document_identity
    assert reconnected.text == peer.text
    await reconnected.leave()


async def test_sync_keeps_mentions_of_deleted_pages_and_stays_writable(world, server, db):
    from .test_page_memory import settle

    trashed = await create(world.editor, world.general, "Old plan")
    hidden = await create(world.editor, world.general, "Old draft", private=True)
    host = await create(world.editor, world.general, "Handbook")
    purged = await create(world.editor, world.general, "Gone plan")
    gone = purged["id"]
    await settle(host["id"], ["Shared text", ("mention", trashed["id"]), ("mention", gone)])
    assert (await world.editor.client.delete(f"/pages/{trashed['id']}")).is_success
    assert (await world.editor.client.delete(f"/pages/{purged['id']}")).is_success
    assert (await world.owner.client.post(f"/pages/{purged['id']}/purge")).is_success
    endpoint = host["id"] + "?capability=1&identity=1"

    # A page in the trash and a purged one: the shared document, as it is.
    peer = await Collaborator.join(server, world.admin, endpoint)
    await peer.delivered()
    assert peer.writable is True
    assert peer.document_identity == "shared"
    update = peer.doc.get_update()
    assert trashed["id"].encode() in update
    assert gone.encode() in update
    await peer.leave()
    await eventually(lambda: uuid.UUID(host["id"]) not in rooms.open_pages)

    # A page the reader could never read stays hidden once in the trash.
    await settle(host["id"], ["Shared text", ("mention", hidden["id"]), ("mention", gone)])
    assert (await world.editor.client.delete(f"/pages/{hidden['id']}")).is_success
    peer = await Collaborator.join(server, world.admin, endpoint)
    await peer.delivered()
    assert peer.writable is False
    assert peer.document_identity != "shared"
    assert hidden["id"].encode() not in peer.doc.get_update()
    assert gone.encode() in peer.doc.get_update()
    await peer.leave()
    await eventually(lambda: uuid.UUID(host["id"]) not in rooms.open_pages)

    # Nor does one purged: it is no more to be told from what never was.
    await db.execute(delete(Page).where(Page.id == uuid.UUID(hidden["id"])))
    await db.commit()
    peer = await Collaborator.join(server, world.admin, endpoint)
    await peer.delivered()
    assert peer.writable is False
    assert hidden["id"].encode() not in peer.doc.get_update()
    assert gone.encode() in peer.doc.get_update()
    await peer.leave()


async def test_sync_keeps_citations_and_boards_that_are_trashed_or_purged_and_stays_writable(
    world, server, db
):
    from syna.memory import service as memory

    from .test_page_memory import note, settle
    from .test_whiteboards_embedding import board, embed, paragraph
    from .test_whiteboards_embedding import store as store_blocks

    owner, editor = world.owner.client, world.editor
    trashed_note = await note(editor, world.general, "Old note")
    purged_note = await note(editor, world.general, "Gone note")
    trashed_board = await board(editor, world.general, "Old board")
    purged_board = await board(editor, world.general, "Gone board")
    hidden_note = await note(world.owner, world.general, "Secret note", level_rank=30)
    hidden_board = await board(world.owner, world.general, "Secret board", level_rank=30)
    assert (await editor.client.delete(f"/memory/items/{trashed_note['id']}")).is_success
    assert (await editor.client.delete(f"/memory/items/{purged_note['id']}")).is_success
    await memory.purge_item(db, uuid.UUID(purged_note["id"]))
    await db.commit()
    for target, purge in ((trashed_board, False), (purged_board, True)):
        assert (await editor.client.delete(f"/whiteboards/{target['id']}")).is_success
        if purge:
            assert (await owner.post(f"/whiteboards/{target['id']}/purge")).is_success
    endpoint = "?capability=1&identity=1"

    async def joined(host: dict, *targets: dict) -> tuple[bool, list[bool]]:
        peer = await Collaborator.join(server, world.admin, host["id"] + endpoint)
        await peer.delivered()
        update = peer.doc.get_update()
        found = [target["id"].encode() in update for target in targets]
        writable = peer.writable
        await peer.leave()
        await eventually(lambda: uuid.UUID(host["id"]) not in rooms.open_pages)
        return writable, found

    # An item in the trash or purged, and a whiteboard likewise: the shared document, as it is.
    items = await create(editor, world.general, "Cites")
    await settle(
        items["id"],
        ["Text", ("cite", trashed_note["id"]), ("cite", purged_note["id"])],
    )
    assert await joined(items, trashed_note, purged_note) == (True, [True, True])
    boards = await create(editor, world.general, "Embeds")
    await store_blocks(
        boards["id"], paragraph("Text"), embed(trashed_board["id"]), embed(purged_board["id"])
    )
    assert await joined(boards, trashed_board, purged_board) == (True, [True, True])

    # What the reader could never open stays hidden.
    secret = await create(editor, world.general, "Secrets")
    await settle(secret["id"], ["Text", ("cite", hidden_note["id"])])
    assert await joined(secret, hidden_note) == (False, [False])
    secret_boards = await create(editor, world.general, "Secret boards")
    await store_blocks(secret_boards["id"], paragraph("Text"), embed(hidden_board["id"]))
    assert await joined(secret_boards, hidden_board) == (False, [False])


async def test_an_agent_edit_keeps_mentions_of_trashed_and_purged_pages_and_the_page_writable(
    world, api, server
):
    from .test_page_memory import settle

    trashed = await create(world.editor, world.general, "Old plan")
    purged = await create(world.editor, world.general, "Gone plan")
    host = await create(world.editor, world.general, "Handbook")
    await settle(host["id"], ["Shared", ("mention", trashed["id"]), ("mention", purged["id"])])
    for target in (trashed, purged):
        assert (await world.editor.client.delete(f"/pages/{target['id']}")).is_success
    assert (await world.owner.client.post(f"/pages/{purged['id']}/purge")).is_success

    _, token = await api.token(world.editor)
    async with connect_mcp(token["token"]) as client:
        await ok(client, "update_page", id=host["id"], markdown="Agent line", mode="append")
    peer = await Collaborator.join(server, world.admin, host["id"] + "?capability=1&identity=1")
    await peer.delivered()
    assert peer.writable is True
    assert peer.document_identity == "shared"
    update = peer.doc.get_update()
    assert trashed["id"].encode() in update
    assert purged["id"].encode() in update
    assert "Agent line" in peer.text
    await peer.leave()


async def test_sync_keeps_references_into_a_trashed_project_and_stays_writable(world, server, api):
    from .test_page_memory import note, settle
    from .test_whiteboards_embedding import board, embed, paragraph
    from .test_whiteboards_embedding import store as store_blocks

    side = (await api.create_project(world.owner, world.acme, "Side"))["id"]
    page = await create(world.owner, side, "Side page")
    item = await note(world.owner, side, "Side note")
    sketch = await board(world.owner, side, "Side board")
    mentioning = await create(world.editor, world.general, "Mentions")
    citing = await create(world.editor, world.general, "Cites")
    embedding = await create(world.editor, world.general, "Embeds")
    await settle(mentioning["id"], ["Text", ("mention", page["id"])])
    await settle(citing["id"], ["Text", ("cite", item["id"])])
    await store_blocks(embedding["id"], paragraph("Text"), embed(sketch["id"]))
    trashed = await world.owner.client.post(f"/trash/project/{side}", json={"name": "Side"})
    assert trashed.status_code == 200, trashed.text

    for host, target, kind in (
        (mentioning, page, "mentions"),
        (citing, item, "citations"),
        (embedding, sketch, "whiteboards"),
    ):
        peer = await Collaborator.join(server, world.admin, host["id"] + "?capability=1&identity=1")
        await peer.delivered()
        assert peer.writable is True
        assert target["id"].encode() in peer.doc.get_update()
        await peer.leave()
        await eventually(lambda host=host: uuid.UUID(host["id"]) not in rooms.open_pages)
        references = (await world.admin.client.get(f"/pages/{host['id']}/references")).json()
        [shown] = references[kind]
        assert (shown.get("page_id") or shown.get("item_id") or shown["whiteboard_id"]) == target[
            "id"
        ]
        assert (shown.get("item") or shown)["state"] == "removed"


async def test_sync_keeps_a_fact_of_a_trashed_project_derived_from_its_own_items(
    world, server, api, db
):
    from syna.memory import service as memory
    from syna.memory.models import FactOrigin, MemoryItemInputs

    from .test_page_memory import note, settle

    side = (await api.create_project(world.owner, world.acme, "Side"))["id"]
    away = (await api.create_project(world.owner, world.acme, "Away"))["id"]
    evidence = await note(world.owner, side, "Side note")
    elsewhere = await note(world.owner, away, "Away note")
    own = await memory.create_fact(
        db, None, body="Own", evidence_ids=[uuid.UUID(evidence["id"])], origin=FactOrigin.AUTO
    )
    lost = await memory.create_fact(
        db, None, body="Lost", evidence_ids=[uuid.UUID(evidence["id"])], origin=FactOrigin.AUTO
    )
    crossing = await memory.create_fact(
        db, None, body="Crossing", evidence_ids=[uuid.UUID(evidence["id"])], origin=FactOrigin.AUTO
    )
    # What a fact was derived from beyond its evidence: an item that is gone, and one of
    # another project that is in the trash as well.
    db.add(MemoryItemInputs(id=lost.id, input_ids=[uuid.uuid4()]))
    db.add(MemoryItemInputs(id=crossing.id, input_ids=[uuid.UUID(elsewhere["id"])]))
    await db.commit()
    hosts = []
    for fact, readable in ((own, True), (lost, False), (crossing, False)):
        host = await create(world.editor, world.general, "Cites")
        await settle(host["id"], ["Text", ("cite", fact.id)])
        hosts.append((host, fact, readable))
    for project, name in ((side, "Side"), (away, "Away")):
        trashed = await world.owner.client.post(f"/trash/project/{project}", json={"name": name})
        assert trashed.status_code == 200, trashed.text

    for host, fact, readable in hosts:
        peer = await Collaborator.join(server, world.admin, host["id"] + "?capability=1&identity=1")
        await peer.delivered()
        assert peer.writable is readable
        assert (str(fact.id).encode() in peer.doc.get_update()) is readable
        await peer.leave()
        await eventually(lambda host=host: uuid.UUID(host["id"]) not in rooms.open_pages)
        references = (await world.admin.client.get(f"/pages/{host['id']}/references")).json()
        assert [citation["item"]["state"] for citation in references["citations"]] == (
            ["removed"] if readable else []
        )


async def test_sync_takes_out_unreachable_references_in_a_trashed_project_or_workspace(
    world, server, api
):
    from .test_page_memory import note, settle
    from .test_whiteboards_embedding import board, embed, paragraph
    from .test_whiteboards_embedding import store as store_blocks

    side = (await api.create_project(world.owner, world.acme, "Side"))["id"]
    hidden_page = await create(world.owner, side, "Secret page", level_rank=30)
    hidden_note = await note(world.owner, side, "Secret note", level_rank=30)
    hidden_board = await board(world.owner, side, "Secret board", level_rank=30)
    foreign_page = await create(world.outsider, world.other_general, "Foreign page")
    foreign_note = await note(world.outsider, world.other_general, "Foreign note")
    foreign_board = await board(world.outsider, world.other_general, "Foreign board")
    hosts = []
    for target in (hidden_page, foreign_page):
        host = await create(world.editor, world.general, "Mentions")
        await settle(host["id"], ["Text", ("mention", target["id"])])
        hosts.append((host, target))
    for target in (hidden_note, foreign_note):
        host = await create(world.editor, world.general, "Cites")
        await settle(host["id"], ["Text", ("cite", target["id"])])
        hosts.append((host, target))
    for target in (hidden_board, foreign_board):
        host = await create(world.editor, world.general, "Embeds")
        await store_blocks(host["id"], paragraph("Text"), embed(target["id"]))
        hosts.append((host, target))
    for path, name in ((f"project/{side}", "Side"), (f"workspace/{world.other}", "Other")):
        trashed = await world.owner.client.post(f"/trash/{path}", json={"name": name})
        assert trashed.status_code == 200, trashed.text

    # Trashed, they are no different from the same targets in an active project: out, and the
    # page is read-only, so that its sync says nothing about them.
    for host, target in hosts:
        peer = await Collaborator.join(server, world.admin, host["id"] + "?capability=1&identity=1")
        await peer.delivered()
        assert peer.writable is False
        assert target["id"].encode() not in peer.doc.get_update()
        await peer.leave()
        await eventually(lambda host=host: uuid.UUID(host["id"]) not in rooms.open_pages)
        references = (await world.admin.client.get(f"/pages/{host['id']}/references")).json()
        assert not any(references[kind] for kind in ("mentions", "citations", "whiteboards"))
