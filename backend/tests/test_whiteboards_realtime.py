"""Whiteboard rooms: Yjs clients connected through the real WebSocket endpoint."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from pycrdt import Doc, Map, create_update_message
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.exceptions import ConnectionClosed

from syna.auth.principal import SESSION_COOKIE
from syna.config import get_settings
from syna.pages import realtime
from syna.whiteboards import document
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.realtime import WhiteboardRoomManager, rooms

from .conftest import Actor, World
from .test_pages_realtime import Collaborator, Server, eventually
from .test_whiteboards import create, label, put_scene, rectangle, upload_image


@pytest.fixture
async def server(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Server]:
    monkeypatch.setattr(realtime, "SAVE_DEBOUNCE_SECONDS", 0.2)
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 0.2)
    running = Server()
    await running.start()
    running.url = running.url.replace("/realtime/pages", "/realtime/whiteboards")
    yield running
    await running.stop()
    await rooms.shutdown()


def draw(doc: Doc, *elements: dict[str, Any], start: int = 0) -> None:
    """Add elements to the scene the way a client binding does."""
    with doc.transaction():
        entries = doc.get("elements", type=Map)
        for index, element in enumerate(elements, start):
            entries[element["id"]] = Map({"el": element, "pos": f"a{index}"})


async def send_drawing(client: Collaborator, *elements: dict[str, Any]) -> None:
    """Draw and send the update without waiting for the server's answer."""
    before = client.doc.get_state()
    draw(client.doc, *elements)
    await client.socket.send(create_update_message(client.doc.get_update(before)))


def ids(client: Collaborator) -> set[str]:
    return set(client.doc.get("elements", type=Map).keys())


async def scene(actor: Actor, board: dict) -> dict:
    response = await actor.client.get(f"/whiteboards/{board['id']}/scene")
    assert response.status_code == 200, response.text
    return response.json()


async def test_two_editors_converge_and_the_server_derives_the_scene(
    world: World, server: Server
) -> None:
    board = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, board)
    bob = await Collaborator.join(server, world.admin, board)
    await alice.synced.wait()
    await bob.synced.wait()

    await alice.edit(lambda doc: draw(doc, rectangle("r1"), label("t1", "Hello", y=10)))
    await eventually(lambda: ids(bob) == {"r1", "t1"})
    await bob.edit(lambda doc: draw(doc, rectangle("r2"), start=5))
    await eventually(lambda: ids(alice) == {"r1", "t1", "r2"})

    # The scene endpoint reflects what editors drew, without waiting for the debounce.
    current = await scene(world.owner, board)
    assert [element["id"] for element in current["elements"]] == ["r1", "t1", "r2"]
    assert current["version"] >= 1
    # A client that joins later receives the whole document.
    carol = await Collaborator.join(server, world.owner, board)
    await carol.synced.wait()
    assert ids(carol) == {"r1", "t1", "r2"}
    for client in (alice, bob, carol):
        await client.leave()
    await eventually(lambda: rooms.open_pages == set())
    stored = (await world.owner.client.get(f"/whiteboards/{board['id']}")).json()
    assert stored["updated_by_id"] in (str(world.editor.id), str(world.admin.id))


async def test_the_scene_survives_leaving_and_reconnecting(
    world: World, server: Server, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Durable")
    alice = await Collaborator.join(server, world.editor, board)
    await alice.edit(lambda doc: draw(doc, rectangle("kept", x=42)))
    await alice.leave()
    await eventually(lambda: rooms.open_pages == set())

    state = await db.scalar(select(Whiteboard.state).where(Whiteboard.id == uuid.UUID(board["id"])))
    assert document.load(state).get("elements", type=Map)["kept"]["el"]["x"] == 42
    bob = await Collaborator.join(server, world.admin, board)
    await bob.synced.wait()
    assert ids(bob) == {"kept"}
    await bob.leave()


async def test_a_live_update_cannot_share_another_boards_image(
    world: World, server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    board = await create(world.admin, world.general, level_rank=0)
    restricted = await create(world.admin, world.general, level_rank=20)
    file = (await upload_image(world.admin, restricted))["file"]
    editor = await Collaborator.join(server, world.admin, board)
    viewer = await Collaborator.join(server, world.viewer, board)
    await editor.synced.wait()
    await viewer.synced.wait()

    before = editor.doc.get_state()
    draw(editor.doc, {"id": "image", "type": "image", "fileId": "foreign"})
    editor.doc.get(document.FILES, type=Map)["foreign"] = file
    await editor.socket.send(create_update_message(editor.doc.get_update(before)))

    assert await editor.closed() == realtime.CLOSE_FORBIDDEN
    assert (await scene(world.viewer, board))["elements"] == []
    assert not ids(viewer)
    await viewer.leave()


@pytest.mark.parametrize("stale", ["trashed", "legacy"])
async def test_a_stale_image_does_not_block_unrelated_live_edits(
    world: World,
    server: Server,
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stale: str,
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    board = await create(world.editor, world.general, level_rank=0)
    board_id = uuid.UUID(board["id"])
    source = (
        board if stale == "trashed" else await create(world.admin, world.general, level_rank=20)
    )
    upload = await upload_image(world.admin, source)
    image = {"id": "image", "type": "image", "fileId": "file"}
    files = {"file": upload["file"]}
    if stale == "trashed":
        saved = await put_scene(world.editor, board, [image], files)
        assert saved.status_code == 200, saved.text
    else:
        doc = Doc()
        document.replace_scene(doc, [image], files)
        await db.execute(
            update(Whiteboard)
            .where(Whiteboard.id == board_id)
            .values(state=doc.get_update(), content_json=document.scene(doc), version=1)
        )
        await db.commit()

    editor = await Collaborator.join(server, world.editor, board)
    await editor.synced.wait()
    assert document.file_references(editor.doc) == files
    if stale == "trashed":
        removed = await world.editor.client.delete(f"/attachments/{upload['attachment_id']}")
        assert removed.status_code == 204, removed.text
        cleaned = await scene(world.editor, board)
        assert cleaned["elements"] == [image]
        assert cleaned["files"] == {}

    await editor.edit(lambda doc: draw(doc, rectangle("shape"), start=1))
    await editor.leave()

    current = await scene(world.editor, board)
    assert [element["id"] for element in current["elements"]] == ["image", "shape"]
    assert current["files"] == {}
    state = await db.scalar(select(Whiteboard.state).where(Whiteboard.id == board_id))
    assert document.file_references(document.load(state)) == {}


async def test_viewers_read_live_but_cannot_write(world: World, server: Server) -> None:
    board = await create(world.owner, world.general, "Public", level_rank=0)
    editor = await Collaborator.join(server, world.editor, board)
    viewer = await Collaborator.join(server, world.viewer, board)
    await editor.edit(lambda doc: draw(doc, rectangle("from-editor")))
    await eventually(lambda: ids(viewer) == {"from-editor"})

    await send_drawing(viewer, rectangle("from-viewer"))
    await viewer.delivered()
    await editor.delivered()

    assert ids(editor) == {"from-editor"}
    assert [e["id"] for e in (await scene(world.owner, board))["elements"]] == ["from-editor"]
    await editor.leave()
    await viewer.leave()


async def test_connections_without_access_are_refused(world: World, server: Server) -> None:
    restricted = await create(world.owner, world.general, "Restricted", level_rank=20)
    secret = await create(world.owner, world.secret, "Plan", level_rank=0)
    trashed = await create(world.owner, world.general, "Gone", level_rank=0)
    await world.owner.client.delete(f"/whiteboards/{trashed['id']}")

    refused = {
        "anonymous": await Collaborator.join(server, None, restricted),
        "invalid session": await Collaborator.join(
            server, None, restricted, headers={"Cookie": f"{SESSION_COOKIE}=forged"}
        ),
        "above clearance": await Collaborator.join(server, world.editor, restricted),
        "private project": await Collaborator.join(server, world.editor, secret),
        "other workspace": await Collaborator.join(server, world.outsider, restricted),
        "trashed": await Collaborator.join(server, world.owner, trashed),
        "unknown": await Collaborator.join(server, world.owner, str(uuid.uuid4())),
    }

    codes = {reason: await client.closed() for reason, client in refused.items()}
    assert codes == {
        "anonymous": 4401,
        "invalid session": 4401,
        "above clearance": 4403,
        "private project": 4403,
        "other workspace": 4403,
        "trashed": 4403,
        "unknown": 4403,
    }
    assert rooms.open_pages == set()


async def test_a_page_id_does_not_open_a_whiteboard_room(world: World, server: Server) -> None:
    from .test_pages import create as create_page

    page = await create_page(world.editor, world.general, "A page", kind="whiteboard")

    client = await Collaborator.join(server, world.editor, page)

    assert await client.closed() == 4403


# --- Revocation -------------------------------------------------------------


async def test_a_removed_member_is_cut_off_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    board = await create(world.editor, world.general, "Shared")
    editor = await Collaborator.join(server, world.editor, board)
    admin = await Collaborator.join(server, world.admin, board)
    await editor.synced.wait()
    await admin.synced.wait()

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    await send_drawing(editor, rectangle("after-suspension"))

    assert await editor.closed() == 4403
    await admin.delivered()
    assert ids(admin) == set()
    assert (await scene(world.owner, board))["elements"] == []
    await admin.leave()


async def test_raising_the_level_above_a_connected_reader_closes_the_connection(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    board = await create(world.editor, world.general, "Shared")
    editor = await Collaborator.join(server, world.editor, board)
    admin = await Collaborator.join(server, world.admin, board)
    await editor.synced.wait()
    await admin.synced.wait()

    raised = await world.admin.client.put(
        f"/whiteboards/{board['id']}/level", json={"level_rank": 20}
    )

    assert raised.status_code == 200
    assert await editor.closed() == 4403
    await admin.edit(lambda doc: draw(doc, rectangle("restricted")))
    assert [e["id"] for e in (await scene(world.admin, board))["elements"]] == ["restricted"]
    await admin.leave()


async def test_trashing_disconnects_everyone_and_a_demotion_makes_read_only(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    board = await create(world.owner, world.general, "Shared", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    editor = await Collaborator.join(server, world.editor, board)
    reader = await Collaborator.join(server, world.admin, board)
    demoted = await Collaborator.join(server, world.editor, other)
    watcher = await Collaborator.join(server, world.admin, other)
    await editor.edit(lambda doc: draw(doc, rectangle("last-words")))

    await world.admin.client.delete(f"/whiteboards/{board['id']}")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )

    assert await editor.closed() == 4403
    assert await reader.closed() == 4403
    await send_drawing(demoted, rectangle("as-viewer"))
    await watcher.delivered()
    await demoted.delivered()
    assert ids(watcher) == set()
    # What was drawn before is in the trash with the whiteboard.
    assert [e["id"] for e in (await scene(world.admin, board))["elements"]] == ["last-words"]
    await demoted.leave()
    await watcher.leave()


# --- Limits -----------------------------------------------------------------


async def test_an_oversized_update_is_refused_with_a_reason_and_not_stored(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_update_bytes", 2000)
    board = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, board)
    bob = await Collaborator.join(server, world.admin, board)
    await alice.edit(lambda doc: draw(doc, rectangle("small")))

    # An image inlined as a data URL, instead of uploaded.
    inlined = {"id": "image", "type": "image", "dataURL": "data:image/png;base64," + "A" * 5000}
    await send_drawing(bob, inlined)

    assert await bob.closed() == 4413
    assert bob.socket.close_reason == "Update too large: the limit is 2000 bytes"
    await alice.edit(lambda doc: draw(doc, rectangle("still-working"), start=3))
    assert [e["id"] for e in (await scene(world.owner, board))["elements"]] == [
        "small",
        "still-working",
    ]
    await alice.leave()


async def test_the_document_cannot_grow_without_bound(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "realtime_max_document_bytes", 4000)
    board = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, board)
    bob = await Collaborator.join(server, world.admin, board)

    with contextlib.suppress(ConnectionClosed):
        for index in range(20):
            await send_drawing(alice, label(f"t{index}", "z" * 400, y=index))
            await asyncio.sleep(0.02)

    assert await alice.closed() == 4413
    assert alice.socket.close_reason == "Document too large: the limit is 4000 bytes"
    await bob.delivered()
    kept = len(ids(bob))
    assert 1 <= kept < 20
    await bob.leave()
    await eventually(lambda: rooms.open_pages == set())
    assert len((await scene(world.owner, board))["elements"]) == kept


# --- Awareness --------------------------------------------------------------


async def test_the_server_stamps_who_a_client_is_in_the_awareness_state(
    world: World, server: Server
) -> None:
    board = await create(world.editor, world.general, "Shared")
    mallory = await Collaborator.join(server, world.editor, board)
    watcher = await Collaborator.join(server, world.admin, board)

    # Claims to be the owner, with the owner's name and a color of their own choosing.
    await mallory.announce(
        {
            "user": {"id": str(world.owner.id), "name": "Olivia Owner", "color": "#000000"},
            "cursor": {"x": 3, "y": 4},
        }
    )
    await eventually(lambda: mallory.doc.client_id in watcher.others)

    seen = watcher.others[mallory.doc.client_id]
    assert seen["user"]["id"] == str(world.editor.id)
    assert seen["user"]["name"] == "Editor"
    assert seen["user"]["color"] != "#000000"
    assert seen["cursor"] == {"x": 3, "y": 4}
    # The same person keeps their color; the state sent back to the client is stamped too.
    await mallory.announce({"cursor": {"x": 5, "y": 6}})
    await eventually(
        lambda: watcher.others[mallory.doc.client_id].get("cursor") == {"x": 5, "y": 6}
    )
    assert watcher.others[mallory.doc.client_id]["user"] == seen["user"]
    assert mallory.awareness[mallory.doc.client_id]["user"] == seen["user"]
    # Viewers are stamped too.
    await mallory.leave()
    await watcher.leave()


# --- Server-side changes reach connected clients ----------------------------


async def test_replacing_the_scene_over_http_reaches_connected_clients(
    world: World, server: Server
) -> None:
    board = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, board)
    await alice.edit(lambda doc: draw(doc, rectangle("drawn-live")))
    read = await scene(world.admin, board)

    # Alice keeps drawing after the other client read the scene: its write would erase her work.
    await alice.edit(lambda doc: draw(doc, rectangle("after-the-read"), start=2))
    stale = await world.admin.client.put(
        f"/whiteboards/{board['id']}/scene",
        json={"base_version": read["version"], "elements": [rectangle("from-import")]},
    )
    assert stale.status_code == 409

    current = await scene(world.admin, board)
    replaced = await world.admin.client.put(
        f"/whiteboards/{board['id']}/scene",
        json={
            "base_version": current["version"],
            "elements": [rectangle("from-import"), label("t", "Imported")],
        },
    )

    assert replaced.status_code == 200
    await eventually(lambda: ids(alice) == {"from-import", "t"})
    # Editing goes on from the replaced scene, and z-order keys leave room to insert between.
    await alice.edit(lambda doc: draw(doc, rectangle("after-import"), start=9))
    assert [e["id"] for e in (await scene(world.owner, board))["elements"]] == [
        "from-import",
        "t",
        "after-import",
    ]
    await alice.leave()


def drawn_elsewhere(element_id: str):
    """A change another API process makes to a board: one more rectangle."""

    def add(doc: Doc) -> bool:
        draw(doc, rectangle(element_id), start=20)
        return True

    return add


async def test_what_another_process_stored_is_never_overwritten(world: World) -> None:
    """With several API processes a board can be open in one and written through another:
    the room merges what is stored, under the row lock, before it stores or checks a version."""
    board = await create(world.editor, world.general, "Shared")
    board_id = uuid.UUID(board["id"])
    url = f"/whiteboards/{board['id']}/scene"
    read = await scene(world.editor, board)

    async with rooms.open(board_id) as room:
        await WhiteboardRoomManager().write(board_id, drawn_elsewhere("elsewhere"))
        # An edit of someone connected here, stored by the room of this process.
        draw(room.doc, rectangle("here"), start=5)
        await rooms.flush(board_id)
        both = await scene(world.editor, board)
        assert {e["id"] for e in both["elements"]} == {"elsewhere", "here"}

        # A server-side write through this process sees the other one's change too.
        await WhiteboardRoomManager().write(board_id, drawn_elsewhere("elsewhere-again"))
        await rooms.write(board_id, drawn_elsewhere("here-again"))
        ids_now = {e["id"] for e in (await scene(world.editor, board))["elements"]}
        assert ids_now == {"elsewhere", "here", "elsewhere-again", "here-again"}

        # Replacing the scene from a version the other process has since moved on from.
        current = await scene(world.editor, board)
        await WhiteboardRoomManager().write(board_id, drawn_elsewhere("elsewhere-last"))
        stale = await world.editor.client.put(
            url, json={"base_version": current["version"], "elements": [rectangle("import")]}
        )
        assert stale.status_code == 409, stale.text
    kept = await scene(world.editor, board)
    assert "elsewhere-last" in {e["id"] for e in kept["elements"]}
    assert kept["version"] > read["version"]


async def test_a_flush_saves_edits_arriving_during_its_read_only_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = await create(world.editor, world.general, "Shared")
    board_id = uuid.UUID(board["id"])
    initial = await scene(world.editor, board)
    started = asyncio.Event()
    resume = asyncio.Event()

    async with rooms.open(board_id) as room:
        stored = room._stored

        async def pause_read(session: AsyncSession):
            started.set()
            await resume.wait()
            return await stored(session)

        monkeypatch.setattr(room, "_stored", pause_read)
        draw(room.doc, rectangle("first"))
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            tasks.create_task(rooms.flush(board_id))
            await started.wait()
            draw(room.doc, rectangle("second"), start=1)
            resume.set()

        await rooms.flush(board_id)
        saved = await scene(world.editor, board)
        assert [element["id"] for element in saved["elements"]] == ["first", "second"]
        assert saved["version"] == initial["version"] + 1


async def test_people_connected_here_receive_what_another_process_stored(
    world: World, server: Server
) -> None:
    board = await create(world.editor, world.general, "Shared")
    alice = await Collaborator.join(server, world.editor, board)
    await alice.edit(lambda doc: draw(doc, rectangle("drawn-live")))
    await rooms.flush(uuid.UUID(board["id"]))

    await WhiteboardRoomManager().write(uuid.UUID(board["id"]), drawn_elsewhere("elsewhere"))

    await eventually(lambda: ids(alice) == {"drawn-live", "elsewhere"})
    await alice.edit(lambda doc: draw(doc, rectangle("after"), start=9))
    await alice.leave()
    stored = await scene(world.editor, board)
    assert {e["id"] for e in stored["elements"]} == {"drawn-live", "elsewhere", "after"}
