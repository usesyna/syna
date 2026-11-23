"""Whiteboards over REST: lifecycle, permissions, scene, images, previews and the memory mirror."""

import asyncio
import json
import random
import uuid
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from PIL import Image
from pycrdt import Doc, Map
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.memory.models import MemoryItem
from syna.storage import tasks as storage_tasks
from syna.storage.models import Attachment
from syna.whiteboards import document, service, tasks
from syna.whiteboards.models import Whiteboard, WhiteboardImage
from syna.whiteboards.realtime import rooms

from .conftest import BACKEND_DIR, Actor, Api, World, wait_until_blocked


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


def blobs(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


async def upload_image(actor: Actor, board: dict, data: bytes | None = None) -> dict:
    response = await actor.client.post(
        f"/whiteboards/{board['id']}/images",
        files={"file": ("logo.png", PNG if data is None else data, "image/png")},
    )
    assert response.status_code == 201, response.text
    return response.json()


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>'


async def create(actor: Actor, project_id: str, title: str = "Board", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/whiteboards", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


def rectangle(element_id: str, **fields) -> dict:
    return {"id": element_id, "type": "rectangle", "x": 0, "y": 0, **fields}


def label(element_id: str, value: str, **fields) -> dict:
    return {"id": element_id, "type": "text", "text": value, "x": 0, "y": 0, **fields}


async def put_scene(actor: Actor, board: dict, elements: list[dict], files: dict | None = None):
    current = (await actor.client.get(f"/whiteboards/{board['id']}/scene")).json()
    return await actor.client.put(
        f"/whiteboards/{board['id']}/scene",
        json={"base_version": current["version"], "elements": elements, "files": files or {}},
    )


def preview_params(scene: dict) -> dict:
    return {key: scene[key] for key in ("version", "scene_hash")}


async def mirror_of(db: AsyncSession, board: dict) -> MemoryItem | None:
    await db.rollback()
    return await db.scalar(
        select(MemoryItem)
        .where(MemoryItem.external_id == board["id"])
        .execution_options(populate_existing=True)
    )


async def waiting_jobs(db: AsyncSession) -> list:
    rows = await db.execute(
        text(
            "SELECT args, queueing_lock, scheduled_at FROM procrastinate_jobs "
            "WHERE task_name = 'whiteboards.mirror' AND status = 'todo'"
        )
    )
    await db.rollback()
    return list(rows)


# --- Lifecycle and permissions ----------------------------------------------


async def test_create_list_rename_and_read(world: World) -> None:
    board = await create(world.editor, world.general, "Architecture")

    assert (board["level_rank"], board["role"], board["version"]) == (10, "editor", 0)
    assert board["created_by_id"] == str(world.editor.id)
    renamed = await world.editor.client.patch(
        f"/whiteboards/{board['id']}", json={"title": "  Architecture v2 "}
    )
    assert renamed.json()["title"] == "Architecture v2"
    listed = await world.viewer.client.get(f"/projects/{world.general}/whiteboards")
    assert listed.status_code == 200
    # The viewer (clearance 0) cannot open a level 10 whiteboard, nor learn it exists.
    assert listed.json() == []
    open_board = await create(world.owner, world.general, "Open", level_rank=0)
    listed = (await world.viewer.client.get(f"/projects/{world.general}/whiteboards")).json()
    assert [item["id"] for item in listed] == [open_board["id"]]
    assert listed[0]["role"] == "viewer"


async def test_roles_clearance_projects_and_workspaces(world: World, api: Api) -> None:
    board = await create(world.owner, world.general, "Board", level_rank=0)
    restricted = await create(world.owner, world.general, "Restricted", level_rank=20)
    secret = await create(world.owner, world.secret, "Plan", level_rank=0)
    url = f"/whiteboards/{board['id']}"

    # A viewer reads but cannot create or change anything.
    assert (await world.viewer.client.get(url)).status_code == 200
    created = await world.viewer.client.post(
        f"/projects/{world.general}/whiteboards", json={"title": "No"}
    )
    assert created.status_code == 403
    assert (await world.viewer.client.patch(url, json={"title": "No"})).status_code == 403
    assert (await world.viewer.client.delete(url)).status_code == 403
    assert (await world.viewer.client.put(url + "/scene", json={})).status_code in (403, 422)
    # Above the clearance, in a private project, in another workspace: not found.
    assert (await world.editor.client.get(f"/whiteboards/{restricted['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/whiteboards/{secret['id']}")).status_code == 404
    assert (await world.outsider.client.get(url)).status_code == 404
    assert (
        await world.outsider.client.get(f"/projects/{world.general}/whiteboards")
    ).status_code in (
        403,
        404,
    )
    assert (await api.client().get(url)).status_code == 401
    # A token reads only what its owner could, and a read-only one cannot write.
    read_only, _ = await api.token(world.editor, read_only=True)
    assert (await read_only.get(url)).status_code == 200
    assert (await read_only.patch(url, json={"title": "No"})).status_code == 403
    capped, _ = await api.token(world.owner, max_level_rank=0)
    assert (await capped.get(f"/whiteboards/{restricted['id']}")).status_code == 404
    assert (await capped.get(url)).status_code == 200
    # Nobody creates above their clearance.
    above = await world.editor.client.post(
        f"/projects/{world.general}/whiteboards", json={"title": "No", "level_rank": 20}
    )
    assert above.status_code == 403


async def test_raising_and_lowering_the_level(api: Api, world: World, db: AsyncSession) -> None:
    board = await create(world.editor, world.general, "Plan")
    url = f"/whiteboards/{board['id']}/level"
    await put_scene(world.editor, board, [label("t", "Quarterly plan")])
    await world.editor.client.get(f"/whiteboards/{board['id']}/scene")
    await tasks.mirror.func(whiteboard_id=board["id"])

    # The editor cannot assign a level above their clearance; the admin can.
    assert (await world.editor.client.put(url, json={"level_rank": 20})).status_code == 403
    raised = await world.admin.client.put(url, json={"level_rank": 20})
    assert raised.status_code == 200
    assert (raised.json()["applied"], raised.json()["from_rank"]) == (True, 10)
    assert [member["name"] for member in raised.json()["lost_access"]] == ["Editor"]
    assert (await world.editor.client.get(f"/whiteboards/{board['id']}")).status_code == 404
    # The memory mirror was raised in the same transaction, before any job ran.
    mirror = await mirror_of(db, board)
    assert mirror is not None
    assert mirror.level_rank == 20
    assert mirror.body == "Quarterly plan"

    unconfirmed = await world.admin.client.put(url, json={"level_rank": 10})
    assert unconfirmed.status_code == 409
    preview = (await world.admin.client.put(url, json={"level_rank": 10, "dry_run": True})).json()
    assert (preview["applied"], [m["name"] for m in preview["gained_access"]]) == (
        False,
        ["Editor"],
    )
    assert (await mirror_of(db, board)).level_rank == 20
    confirmed = await world.admin.client.put(url, json={"level_rank": 10, "confirm_lowering": True})
    assert confirmed.json()["applied"] is True
    assert (await mirror_of(db, board)).level_rank == 10
    recorded = (await api.audit(world.owner, world.acme, action="whiteboard.change_level"))[0]
    assert recorded["metadata"]["from"] == 20
    assert recorded["metadata"]["gained_access"] == 1
    assert (await world.admin.client.put(url, json={"level_rank": 99})).status_code in (
        404,
        409,
        422,
    )


async def test_trash_restore_and_purge(world: World, db: AsyncSession, storage_dir: Path) -> None:
    board = await create(world.editor, world.general, "Sketch", level_rank=0)
    url = f"/whiteboards/{board['id']}"
    await put_scene(world.editor, board, [label("t", "Remember the milk")])
    await tasks.mirror.func(whiteboard_id=board["id"])

    assert (await world.viewer.client.delete(url)).status_code == 403
    assert (await world.editor.client.delete(url)).status_code == 204
    assert (await world.editor.client.post(url + "/purge")).status_code == 403

    trash = (await world.editor.client.get(f"/projects/{world.general}/whiteboard-trash")).json()
    assert [item["id"] for item in trash] == [board["id"]]
    assert datetime.fromisoformat(trash[0]["purge_at"]) - datetime.fromisoformat(
        trash[0]["trashed_at"]
    ) == timedelta(days=30)
    assert (
        await world.viewer.client.get(f"/projects/{world.general}/whiteboard-trash")
    ).status_code == 403
    assert (await world.editor.client.get(f"/projects/{world.general}/whiteboards")).json() == []
    # Changing a trashed whiteboard is refused, and its mirror is hidden.
    assert (await world.editor.client.patch(url, json={"title": "x"})).status_code == 409
    assert (await mirror_of(db, board)).trashed_at is not None

    restored = await world.editor.client.post(url + "/restore")
    assert restored.status_code == 200
    assert restored.json()["trashed_at"] is None
    assert (await mirror_of(db, board)).trashed_at is None
    assert (await world.editor.client.post(url + "/restore")).status_code == 409
    assert (await world.admin.client.post(url + "/purge")).status_code == 409

    image = await upload_image(world.editor, board)
    assert len(blobs(storage_dir)) == 1
    await world.editor.client.delete(url)
    # A trashed whiteboard keeps its images from whoever could not open the whiteboard.
    assert (
        await world.viewer.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 200
    assert (
        await world.outsider.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 404
    assert (await world.admin.client.post(url + "/purge")).status_code == 204
    assert (await world.admin.client.get(url)).status_code == 404
    assert await mirror_of(db, board) is None
    # The images go with it: the attachment, its link and, through the purge job, the blob.
    assert (
        await world.admin.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 404
    await storage_tasks.purge.func()
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 0
    assert await db.scalar(select(func.count()).select_from(WhiteboardImage)) == 0
    assert blobs(storage_dir) == []


async def test_expired_trash_is_purged_by_the_scheduler_function(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    old = await create(world.editor, world.general, "Old")
    await upload_image(world.editor, old)
    await upload_image(world.editor, await create(world.editor, world.general, "Untouched"))
    recent = await create(world.editor, world.general, "Recent")
    kept = await create(world.editor, world.general, "Kept")
    for board in (old, recent):
        await world.editor.client.delete(f"/whiteboards/{board['id']}")
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(recent["id"]))
        .values(trashed_at=datetime.now(UTC) + timedelta(days=1))
    )
    await db.commit()

    assert await service.purge_expired_trash(db) == 0
    purged = await service.purge_expired_trash(
        db, now=datetime.now(UTC) + timedelta(days=30, hours=1)
    )
    await db.commit()
    await storage_tasks.purge.func()

    assert purged == 1
    assert len(blobs(storage_dir)) == 1
    assert await db.scalar(select(func.count()).select_from(Attachment)) == 1
    assert set((await db.scalars(select(Whiteboard.title))).all()) == {
        "Recent",
        "Kept",
        "Untouched",
    }
    assert await mirror_of(db, old) is None
    assert await mirror_of(db, kept) is not None
    await tasks.purge_trash.func()


async def hold_raised(db: AsyncSession, board: dict, level: int) -> None:
    """Raise a whiteboard in a transaction the test keeps open: it holds the lock of the row."""
    board_id = uuid.UUID(board["id"])
    await db.execute(select(Whiteboard.id).where(Whiteboard.id == board_id).with_for_update())
    await db.execute(update(Whiteboard).where(Whiteboard.id == board_id).values(level_rank=level))


async def level_of(db: AsyncSession, board: dict) -> int:
    await db.rollback()
    return await db.scalar(
        select(Whiteboard.level_rank).where(Whiteboard.id == uuid.UUID(board["id"]))
    )


async def test_a_level_change_waiting_for_the_whiteboard_is_checked_again_against_it_as_it_is_now(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Plan", level_rank=0)
    found = await service.get_whiteboard(db, world.owner.principal, uuid.UUID(board["id"]))
    await service.change_level(
        db, world.owner.principal, found, 30, confirm_lowering=False, dry_run=False
    )

    lowering = asyncio.create_task(
        world.editor.client.put(
            f"/whiteboards/{board['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
        )
    )
    await wait_until_blocked(lowering)
    await db.commit()

    assert (await lowering).status_code == 404
    assert await level_of(db, board) == 30


@pytest.mark.parametrize(
    ("trashed", "who", "method", "path", "body"),
    [
        (False, "editor", "PATCH", "", {"json": {"title": "Renamed"}}),
        (False, "editor", "DELETE", "", {}),
        (False, "editor", "POST", "/move", {}),
        (False, "editor", "PUT", "/scene", {"json": {"base_version": 0, "elements": []}}),
        (False, "editor", "PUT", "/preview", {"content": PNG}),
        (False, "editor", "POST", "/images", {"files": {"file": ("a.png", PNG, "image/png")}}),
        (True, "editor", "POST", "/restore", {}),
        (True, "admin", "POST", "/purge", {}),
    ],
)
async def test_a_change_waiting_for_the_whiteboard_is_refused_when_access_is_gone_meanwhile(
    world: World,
    api: Api,
    db: AsyncSession,
    trashed: bool,
    who: str,
    method: str,
    path: str,
    body: dict,
) -> None:
    board = await create(world.editor, world.general, "Plan", level_rank=0)
    url = f"/whiteboards/{board['id']}"
    if trashed:
        assert (await world.editor.client.delete(url)).status_code == 204
    if path == "/move":
        body = {
            "json": {"project_id": (await api.create_project(world.owner, world.acme, "D"))["id"]}
        }
    if path == "/preview":
        scene = (await world.editor.client.get(f"{url}/scene")).json()
        body = {**body, "headers": {"Content-Type": "image/png"}, "params": preview_params(scene)}
    await hold_raised(db, board, 30)

    actor: Actor = getattr(world, who)
    changing = asyncio.create_task(actor.client.request(method, url + path, **body))
    await wait_until_blocked(changing)
    await db.commit()

    assert (await changing).status_code == 404
    await db.rollback()
    row = await db.get(Whiteboard, uuid.UUID(board["id"]), populate_existing=True)
    assert row is not None
    assert (row.title, row.project_id, row.preview_type) == ("Plan", uuid.UUID(world.general), None)
    assert (row.trashed_at is not None) is trashed
    assert await db.scalar(select(func.count()).select_from(WhiteboardImage)) == 0


async def test_an_image_uploaded_while_the_whiteboard_changes_takes_its_current_project_and_level(
    world: World, api: Api, db: AsyncSession
) -> None:
    other = (await api.create_project(world.owner, world.acme, "Docs"))["id"]
    board = await create(world.editor, world.general, "Pictures", level_rank=0)
    found = await service.get_whiteboard(db, world.owner.principal, uuid.UUID(board["id"]))
    await service.move_whiteboard(db, world.owner.principal, found, uuid.UUID(other))
    found = await service.get_whiteboard(db, world.owner.principal, uuid.UUID(board["id"]))
    await service.change_level(
        db, world.owner.principal, found, 10, confirm_lowering=False, dry_run=False
    )

    uploading = asyncio.create_task(
        world.editor.client.post(
            f"/whiteboards/{board['id']}/images", files={"file": ("a.png", PNG, "image/png")}
        )
    )
    await wait_until_blocked(uploading)
    await db.commit()

    uploaded = await uploading
    assert uploaded.status_code == 201, uploaded.text
    attachment = await db.get(
        Attachment, uuid.UUID(uploaded.json()["attachment_id"]), populate_existing=True
    )
    assert attachment is not None
    assert (str(attachment.project_id), attachment.level_rank) == (other, 10)
    # Whoever could read the old project at the old level, and not the new one, cannot read it.
    assert (await world.viewer.client.get(f"/attachments/{attachment.id}")).status_code == 404


async def test_trashing_an_image_waiting_for_the_whiteboard_is_checked_again(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Pictures", level_rank=0)
    image = await upload_image(world.editor, board)
    found = await service.get_whiteboard(db, world.owner.principal, uuid.UUID(board["id"]))
    await service.change_level(
        db, world.owner.principal, found, 30, confirm_lowering=False, dry_run=False
    )

    trashing = asyncio.create_task(
        world.editor.client.delete(f"/attachments/{image['attachment_id']}")
    )
    await wait_until_blocked(trashing)
    await db.commit()

    assert (await trashing).status_code == 404
    attachment = await db.get(Attachment, uuid.UUID(image["attachment_id"]), populate_existing=True)
    assert attachment is not None
    assert (attachment.level_rank, attachment.trashed_at) == (30, None)


async def test_move_to_another_project(world: World, api: Api, db: AsyncSession) -> None:
    other = (await api.create_project(world.owner, world.acme, "Docs"))["id"]
    board = await create(world.editor, world.general, "Moving", level_rank=0)
    url = f"/whiteboards/{board['id']}/move"

    assert (await world.viewer.client.post(url, json={"project_id": other})).status_code == 403
    assert (
        await world.editor.client.post(url, json={"project_id": world.secret})
    ).status_code == 404
    # The other workspace is not reachable from this one.
    foreign = await world.editor.client.post(url, json={"project_id": world.other_general})
    assert foreign.status_code in (403, 409)

    moved = await world.editor.client.post(url, json={"project_id": other})

    assert moved.status_code == 200
    assert moved.json()["project_id"] == other
    assert [
        b["id"] for b in (await world.editor.client.get(f"/projects/{other}/whiteboards")).json()
    ] == [board["id"]]
    assert (await world.editor.client.get(f"/projects/{world.general}/whiteboards")).json() == []
    assert str((await mirror_of(db, board)).project_id) == other


# --- Scene ------------------------------------------------------------------


async def test_the_scene_is_replaced_with_a_base_version(world: World) -> None:
    board = await create(world.editor, world.general, "Scene", level_rank=0)
    empty = (await world.viewer.client.get(f"/whiteboards/{board['id']}/scene")).json()
    assert empty == {"version": 0, "elements": [], "files": {}} or empty["elements"] == []

    elements = [rectangle("back"), rectangle("middle", isDeleted=True), rectangle("front")]
    first = await world.editor.client.put(
        f"/whiteboards/{board['id']}/scene",
        json={"base_version": empty["version"], "elements": elements},
    )

    assert first.status_code == 200, first.text
    scene = first.json()
    assert scene["version"] == 1
    # Back to front, without what is deleted.
    assert [element["id"] for element in scene["elements"]] == ["back", "front"]
    assert (await world.viewer.client.get(f"/whiteboards/{board['id']}/scene")).json() == scene
    stale = await world.editor.client.put(
        f"/whiteboards/{board['id']}/scene",
        json={"base_version": empty["version"], "elements": []},
    )
    assert stale.status_code == 409
    assert "version 1" in stale.json()["detail"]
    assert (await world.editor.client.get(f"/whiteboards/{board['id']}/scene")).json() == scene
    # The write is the read of an editor who knows the current version.
    again = await put_scene(world.editor, board, [rectangle("only")])
    assert [e["id"] for e in again.json()["elements"]] == ["only"]
    assert again.json()["version"] == 2


async def test_a_scene_must_be_well_formed_and_hold_references_not_images(world: World) -> None:
    board = await create(world.editor, world.general, "Scene", level_rank=0)
    url = f"/whiteboards/{board['id']}/scene"

    for elements in (
        [rectangle("a"), rectangle("a")],
        [{"type": "rectangle"}],
        [{"id": "a"}],
    ):
        response = await world.editor.client.put(
            url, json={"base_version": 0, "elements": elements}
        )
        assert response.status_code == 422
    inlined = {
        "image-1": {
            "mimeType": "image/png",
            "dataURL": "data:image/png;base64,AAAA",
            "id": "image-1",
        }
    }
    response = await world.editor.client.put(
        url, json={"base_version": 0, "elements": [], "files": inlined}
    )
    assert response.status_code == 422
    assert (
        await world.viewer.client.put(url, json={"base_version": 0, "elements": []})
    ).status_code == 403


def nested(depth: int) -> list:
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    ("element", "field"),
    [
        ({"id": "x", "type": "image", "fileId": []}, "fileId"),
        ({"id": "x", "type": "image", "fileId": {"a": 1}}, "fileId"),
        ({"id": "x", "type": "text", "text": ["not", "text"]}, "text"),
        ({"id": "x", "type": "frame", "name": 7}, "name"),
        ({"id": "x", "type": "rectangle", "index": 3}, "index"),
        ({"id": "x", "type": "rectangle", "width": "wide"}, "width"),
        ({"id": "x", "type": "rectangle", "x": True}, "x"),
        ({"id": "x", "type": "rectangle", "y": 10**400}, "y"),
        ({"id": "x", "type": "rectangle", "customData": {"n": 2**70}}, "customData"),
        ({"id": "x", "type": "rectangle", "customData": nested(100)}, "customData"),
    ],
)
async def test_a_scene_with_values_the_server_cannot_read_is_refused_with_a_reason(
    world: World, element: dict, field: str
) -> None:
    board = await create(world.editor, world.general, "Scene", level_rank=0)
    url = f"/whiteboards/{board['id']}/scene"

    response = await world.editor.client.put(
        url, json={"base_version": 0, "elements": [rectangle("ok"), element]}
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "whiteboard.invalid_element"
    assert response.json()["params"] == {"index": 1, "field": field}
    scene = (await world.editor.client.get(url)).json()
    assert (scene["version"], scene["elements"], scene["files"]) == (0, [], {})


@pytest.mark.parametrize(
    ("elements", "files", "code"),
    [
        ('{"id": "x", "type": "rectangle", "x": NaN}', "{}", "whiteboard.invalid_element"),
        (
            '{"id": "x", "type": "rectangle", "height": Infinity}',
            "{}",
            "whiteboard.invalid_element",
        ),
        ('{"id": "x", "type": "text", "text": "\\ud800"}', "{}", "whiteboard.invalid_element"),
        (
            "",
            '{"\\ud800": {"attachmentId": "' + str(uuid.uuid4()) + '", "mimeType": "image/png"}}',
            "whiteboard.invalid_files",
        ),
    ],
)
async def test_a_scene_with_numbers_or_text_json_cannot_hold_is_refused(
    world: World, elements: str, files: str, code: str
) -> None:
    board = await create(world.editor, world.general, "Scene", level_rank=0)

    response = await world.editor.client.put(
        f"/whiteboards/{board['id']}/scene",
        content=f'{{"base_version": 0, "elements": [{elements}], "files": {files}}}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


def odd_value(rng: random.Random, depth: int = 0) -> object:
    """A value a client may have written anywhere in the document, sensible or not."""
    kind = rng.randrange(12 if depth < 4 else 8)
    if kind == 0:
        return None
    if kind == 1:
        return rng.choice([True, False])
    if kind == 2:
        return rng.choice([0, -1, 2**63 - 1, -(2**63), 2**53 + 1])
    if kind == 3:
        return rng.choice([0.5, 1e308, -1e308, float("nan"), float("inf"), -0.0])
    if kind == 4:
        return rng.choice(["", "a0", "\x00", "Ünïcødé ✓", "x" * 20_000, "z" * 3])
    if kind == 5:
        return rng.choice(["text", "image", "frame", "magicframe", "rectangle"])
    if kind == 6:
        return nested(rng.choice([1, 50, 3000]))
    if kind == 7:
        return {}
    if kind in (8, 9):
        return {
            rng.choice(["id", "type", "text", "name", "fileId", "x", "y", "isDeleted", "w"]): (
                odd_value(rng, depth + 1)
            )
            for _ in range(rng.randrange(6))
        }
    return [odd_value(rng, depth + 1) for _ in range(rng.randrange(4))]


def odd_document(rng: random.Random, file: dict | None = None) -> Doc:
    doc = Doc()
    with doc.transaction():
        elements = doc.get(document.ELEMENTS, type=Map)
        files = doc.get(document.FILES, type=Map)
        for index in range(rng.randrange(1, 6)):
            shape = rng.randrange(4)
            if shape == 0:
                elements[f"e{index}"] = odd_value(rng)
            elif shape == 1:
                elements[f"e{index}"] = Map({"el": odd_value(rng), "pos": odd_value(rng)})
            else:
                element = {"id": f"e{index}", "type": odd_value(rng)}
                for key in ("text", "name", "fileId", "x", "y", "isDeleted"):
                    if rng.random() < 0.5:
                        element[key] = odd_value(rng)
                elements[f"e{index}"] = Map({"el": element, "pos": odd_value(rng)})
            files[rng.choice(["f", "e1", str(index)])] = odd_value(rng)
        elements["survivor"] = Map(
            {"el": label("survivor", "Still searchable", fileId="f"), "pos": "a0"}
        )
        files["f"] = file or {"attachmentId": str(uuid.uuid4()), "mimeType": "image/png"}
    return doc


def test_odd_values_in_the_document_never_stop_the_scene_and_text_from_being_derived() -> None:
    rng = random.Random(20261117)
    for _ in range(300):
        text, scene = document.derive(odd_document(rng))

        assert "Still searchable" in text.splitlines()
        assert "survivor" in [element.get("id") for element in scene["elements"]]
        assert "f" in scene["files"]
        # What is stored is plain JSON PostgreSQL accepts.
        stored = json.dumps(scene, allow_nan=False)
        assert "\\u0000" not in stored
        assert "\x00" not in text


async def test_a_scene_with_odd_values_is_stored_read_mirrored_and_previewed(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Odd", level_rank=0)
    board_id = uuid.UUID(board["id"])
    rng = random.Random(1117)
    file = (await upload_image(world.editor, board))["file"]

    for _ in range(5):
        odd = odd_document(rng, file)
        async with rooms.open(board_id) as room, room.lock:
            # As if a client had sent it: the update reaches the live document.
            room.doc.apply_update(odd.get_update())
            room.dirty = True
            await room.store()

        scene = await world.viewer.client.get(f"/whiteboards/{board['id']}/scene")
        assert scene.status_code == 200, scene.text
        assert "survivor" in [element.get("id") for element in scene.json()["elements"]]
        await tasks.mirror.func(whiteboard_id=board["id"])
        assert "Still searchable" in (await mirror_of(db, board)).body
        preview = await world.editor.client.put(
            f"/whiteboards/{board['id']}/preview",
            params=preview_params(scene.json()),
            content=PNG,
            headers={"Content-Type": "image/png"},
        )
        assert preview.status_code == 204
        assert (await world.viewer.client.get(f"/whiteboards/{board['id']}/preview")).content == PNG
    # The well-formed edits made afterwards are stored as usual.
    replaced = await put_scene(world.editor, board, [label("t", "After the junk")])
    assert replaced.status_code == 200, replaced.text
    assert [element["id"] for element in replaced.json()["elements"]] == ["t"]


async def test_a_scene_over_the_document_limit_is_refused(world: World, monkeypatch) -> None:
    from syna.config import get_settings

    monkeypatch.setattr(get_settings(), "realtime_max_document_bytes", 2000)
    board = await create(world.editor, world.general, "Scene", level_rank=0)

    response = await put_scene(world.editor, board, [label("t", "x" * 5000)])

    assert response.status_code == 413
    assert (await world.editor.client.get(f"/whiteboards/{board['id']}/scene")).json()[
        "elements"
    ] == []


# --- The text of a scene ----------------------------------------------------


def test_text_comes_from_text_elements_labels_and_frames_top_to_bottom() -> None:
    elements = [
        label("lower", "Second line", y=200),
        {"id": "frame", "type": "frame", "name": "Roadmap", "x": 0, "y": -50},
        rectangle("box"),
        label("upper-right", "Right", y=100, x=50),
        label("upper-left", "Left", y=100, x=0),
        label("empty", "   ", y=300),
        {"id": "line", "type": "arrow", "points": [[0, 0]]},
    ]

    assert document.text_of(elements) == "Roadmap\nLeft\nRight\nSecond line"


# --- Images -----------------------------------------------------------------


async def test_images_are_attachments_bound_to_the_whiteboard(
    world: World, api: Api, db: AsyncSession
) -> None:
    other = (await api.create_project(world.owner, world.acme, "Docs"))["id"]
    board = await create(world.editor, world.general, "Pictures", level_rank=0)
    url = f"/whiteboards/{board['id']}/images"

    uploaded = await world.editor.client.post(url, files={"file": ("logo.png", PNG, "image/png")})

    assert uploaded.status_code == 201, uploaded.text
    image = uploaded.json()
    assert image["file"]["mimeType"] == "image/png"
    assert image["file"]["attachmentId"] == image["attachment_id"]
    assert image["url"] == f"/api/v1/attachments/{image['attachment_id']}/content"
    attachment = (await world.editor.client.get(f"/attachments/{image['attachment_id']}")).json()
    assert (attachment["project_id"], attachment["level_rank"]) == (world.general, 0)
    # The reference goes in the scene; the scene keeps nothing but the reference.
    scene = await put_scene(
        world.editor,
        board,
        [{"id": "i", "type": "image", "fileId": "file-1", "x": 0, "y": 0}],
        {"file-1": image["file"]},
    )
    assert scene.json()["files"]["file-1"]["attachmentId"] == image["attachment_id"]

    assert (
        await world.viewer.client.post(url, files={"file": ("a.png", PNG, "image/png")})
    ).status_code == 403
    text_file = await world.editor.client.post(url, files={"file": ("a.txt", b"hi", "text/plain")})
    assert text_file.status_code == 415

    # The image follows the whiteboard: raised with it, moved with it.
    await world.admin.client.put(f"/whiteboards/{board['id']}/level", json={"level_rank": 20})
    await world.admin.client.post(f"/whiteboards/{board['id']}/move", json={"project_id": other})
    row = await db.scalar(
        select(Attachment).where(Attachment.id == uuid.UUID(image["attachment_id"]))
    )
    await db.refresh(row)
    assert (str(row.project_id), row.level_rank) == (other, 20)
    assert (
        await world.editor.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 404

    # Lowering is explicit, says how many images come along, and brings them: nobody who
    # can read the lowered whiteboard sees a broken image.
    level = f"/whiteboards/{board['id']}/level"
    preview = (await world.admin.client.put(level, json={"level_rank": 10, "dry_run": True})).json()
    assert preview["images"] == 1
    assert (
        await world.editor.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 404
    lowered = await world.admin.client.put(level, json={"level_rank": 10, "confirm_lowering": True})
    assert (lowered.json()["applied"], lowered.json()["images"]) == (True, 1)
    assert (
        await world.editor.client.get(f"/attachments/{image['attachment_id']}")
    ).status_code == 200
    again = (await world.admin.client.put(level, json={"level_rank": 10, "dry_run": True})).json()
    assert again["images"] == 0
    recorded = (await api.audit(world.owner, world.acme, action="whiteboard.change_level"))[0]
    assert recorded["metadata"]["images"] == 1


# --- Preview ----------------------------------------------------------------


@pytest.mark.parametrize(
    "ownership", ["foreign_restricted", "foreign_readable", "owned_misaligned"]
)
async def test_invalid_image_refs_are_rejected_on_scene_write_and_preview(
    world: World, db: AsyncSession, ownership: str
) -> None:
    board = await create(world.admin, world.general, level_rank=0)
    source = (
        board
        if ownership == "owned_misaligned"
        else await create(
            world.admin, world.general, level_rank=20 if ownership == "foreign_restricted" else 0
        )
    )
    file = (await upload_image(world.admin, source))["file"]
    if ownership == "owned_misaligned":
        await db.execute(
            update(Attachment)
            .where(Attachment.id == uuid.UUID(file["attachmentId"]))
            .values(level_rank=20)
        )
        await db.commit()
    snapshot = {
        "elements": [{"id": "image", "type": "image", "fileId": "file"}],
        "files": {"file": file},
    }
    rejected = await put_scene(world.admin, board, snapshot["elements"], snapshot["files"])
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "whiteboard.invalid_image"

    # A stored scene and cached preview from before the ownership check.
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(board["id"]))
        .values(content_json=snapshot, version=1, preview=PNG, preview_type="image/png")
    )
    await db.commit()
    url = f"/whiteboards/{board['id']}/preview"
    stored = await world.admin.client.put(
        url,
        params={"version": 1, "scene_hash": document.scene_hash(snapshot)},
        content=PNG,
        headers={"Content-Type": "image/png"},
    )
    assert stored.status_code == 422, stored.text
    assert (await world.viewer.client.get(url)).status_code == 404


async def test_image_copy_is_owned_by_the_destination_and_preserves_scope(world: World) -> None:
    board = await create(world.admin, world.general, level_rank=10)
    readable = await create(world.admin, world.general, level_rank=0)
    restricted = await create(world.admin, world.general, level_rank=20)
    permitted = (await upload_image(world.admin, readable))["attachment_id"]
    denied = (await upload_image(world.admin, restricted))["attachment_id"]
    url = f"/whiteboards/{board['id']}/images"

    rejected = await world.admin.client.post(f"{url}/{denied}/copy")
    assert rejected.status_code == 403, rejected.text
    assert rejected.json()["code"] == "whiteboard.image_scope"
    stored = await world.admin.client.post(f"{url}/{permitted}/copy")
    assert stored.status_code == 201, stored.text
    copy = stored.json()
    assert copy["attachment_id"] != permitted
    attachment = await world.editor.client.get(f"/attachments/{copy['attachment_id']}")
    assert attachment.json()["level_rank"] == 10
    image = {"id": "image", "type": "image", "fileId": "file"}
    assert (await put_scene(world.admin, board, [image], {"file": copy["file"]})).status_code == 200


async def test_upgrade_removes_foreign_image_references_from_legacy_boards(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.admin, world.general, level_rank=0)
    restricted = await create(world.admin, world.general, level_rank=20)
    own = (await upload_image(world.admin, board))["file"]
    foreign = (await upload_image(world.admin, restricted))["file"]
    elements = [
        rectangle("shape"),
        {"id": "owned", "type": "image", "fileId": "owned"},
        {"id": "foreign", "type": "image", "fileId": "foreign"},
    ]
    doc = Doc()
    document.replace_scene(doc, elements, {"owned": own, "foreign": foreign, "unused": foreign})
    board_id = uuid.UUID(board["id"])
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == board_id)
        .values(
            state=doc.get_update(),
            content_json=document.scene(doc),
            version=1,
            preview=PNG,
            preview_type="image/png",
        )
    )
    migration = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini")).get_revision(
        "d83d86d684c2"
    )

    def upgrade(connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            migration.module.upgrade()

    await (await db.connection()).run_sync(upgrade)
    row = (
        await db.execute(
            select(
                Whiteboard.state,
                Whiteboard.content_json,
                Whiteboard.version,
                Whiteboard.preview_type,
            ).where(Whiteboard.id == board_id)
        )
    ).one()
    assert row.content_json == {"elements": elements, "files": {"owned": own}}
    assert document.file_references(document.load(row.state)) == {"owned": own}
    assert row.version == 2
    assert row.preview_type is None


async def test_worker_embeds_board_owned_images_and_outline_omits_pixels(world: World) -> None:
    png = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
    )
    board = await create(world.editor, world.general, level_rank=0)
    file = (await upload_image(world.editor, board, png))["file"]
    image = {"id": "image", "type": "image", "fileId": "file", "width": 60, "height": 60}
    assert (await put_scene(world.editor, board, [image], {"file": file})).status_code == 200
    url = f"/whiteboards/{board['id']}/preview"
    outline = await world.viewer.client.get(url, params={"outline": True})
    assert outline.status_code == 200
    assert b"<rect" in outline.content
    assert b"data:image" not in outline.content

    await tasks.render_preview.func(whiteboard_id=board["id"])

    response = await world.viewer.client.get(url)
    root = ElementTree.fromstring(response.content)
    [embedded] = root.findall(".//{*}image")
    [use] = root.findall(".//{*}use")
    assert use.attrib["href"] == f"#{embedded.attrib['id']}"
    mime, encoded = embedded.attrib["href"].split(",", 1)
    assert mime == "data:image/png;base64"
    assert b64decode(encoded) == png


async def test_unresolved_images_leave_a_placeholder_in_the_worker_preview(world: World) -> None:
    board = await create(world.editor, world.general, level_rank=0)
    image = {"id": "image", "type": "image", "fileId": "missing", "width": 60, "height": 30}
    scene = await put_scene(world.editor, board, [rectangle("shape", width=20), image])
    assert scene.status_code == 200, scene.text

    await tasks.render_preview.func(whiteboard_id=board["id"])

    url = f"/whiteboards/{board['id']}/preview"
    response = await world.viewer.client.get(url)
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    rectangle_shape, placeholder = root.findall(".//{*}rect")
    assert float(rectangle_shape.get("width")) == 20
    assert float(placeholder.get("width")) == 60
    assert placeholder.get("stroke-dasharray") is not None
    assert not root.findall(".//{*}image")

    uploaded = await world.editor.client.put(
        url, params=preview_params(scene.json()), content=PNG, headers={"Content-Type": "image/png"}
    )
    assert uploaded.status_code == 204, uploaded.text


async def test_worker_downsamples_large_images_to_fit_one_preview(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    board = await create(world.editor, world.general, level_rank=0)
    rng = random.Random(66)
    files = {}
    elements = []
    for index in range(2):
        key = f"image-{index}"
        png = BytesIO()
        size = 480
        Image.frombytes("RGB", (size, size), rng.randbytes(size * size * 3)).save(png, format="PNG")
        assert 512 * 1024 < png.tell() < 1024 * 1024
        files[key] = (await upload_image(world.editor, board, png.getvalue()))["file"]
        elements.append({"id": key, "type": "image", "fileId": key, "x": 50 * index})
    saved = await put_scene(world.editor, board, elements, files)
    assert saved.status_code == 200, saved.text

    await tasks.render_preview.func(whiteboard_id=board["id"])

    response = await world.viewer.client.get(f"/whiteboards/{board['id']}/preview")
    assert response.status_code == 200
    assert len(response.content) <= service.PREVIEW_MAX_BYTES
    root = ElementTree.fromstring(response.content)
    embedded = root.findall(".//{*}image")
    assert len(embedded) == 2
    assert len(root.findall(".//{*}use")) == 2
    for image in embedded:
        data = b64decode(image.attrib["href"].split(",", 1)[1])
        with Image.open(BytesIO(data)) as thumbnail:
            assert 0 < max(thumbnail.size) < size


async def test_worker_clips_image_to_crop_before_flipping(world: World) -> None:
    png = BytesIO()
    image = Image.new("RGB", (4, 2), "red")
    image.paste("blue", (2, 0, 4, 2))
    image.save(png, format="PNG")
    board = await create(world.editor, world.general, level_rank=0)
    file = (await upload_image(world.editor, board, png.getvalue()))["file"]
    element = {
        "id": "cropped",
        "type": "image",
        "fileId": "file",
        "width": 60,
        "height": 40,
        "crop": {"x": 2, "y": 0, "width": 2, "height": 2, "naturalWidth": 4, "naturalHeight": 2},
        "scale": [-1, 1],
    }
    saved = await put_scene(world.editor, board, [element], {"file": file})
    assert saved.status_code == 200, saved.text

    await tasks.render_preview.func(whiteboard_id=board["id"])

    response = await world.viewer.client.get(f"/whiteboards/{board['id']}/preview")
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    [flipped] = root.findall("./{*}g/{*}g")
    assert flipped.get("transform") == "translate(60.0 0) scale(-60.0 40.0)"
    [crop] = flipped.findall("./{*}svg")
    assert [float(value) for value in crop.attrib["viewBox"].split()] == [0.5, 0, 0.5, 1]
    assert crop.get("overflow") == "hidden"
    [embedded] = root.findall(".//{*}image")
    [use] = crop.findall("./{*}use")
    assert use.get("href") == f"#{embedded.attrib['id']}"


async def test_pending_outline_uses_board_permissions_and_omits_text(world: World) -> None:
    board = await create(world.admin, world.general, level_rank=20)
    url = f"/whiteboards/{board['id']}/preview"
    assert (await world.admin.client.get(url, params={"outline": True})).status_code == 404
    value = "<script>hello & goodbye</script>"
    scene = await put_scene(
        world.admin,
        board,
        [rectangle("shape", strokeColor="url(https://example.org/paint)"), label("text", value)],
    )
    assert scene.status_code == 200, scene.text
    outline = await world.admin.client.get(url, params={"outline": True})
    assert outline.status_code == 200
    assert b"<rect" in outline.content
    assert b"goodbye" not in outline.content
    assert (await world.editor.client.get(url, params={"outline": True})).status_code == 404
    assert (await world.admin.client.get(url)).status_code == 404

    await tasks.render_preview.func(whiteboard_id=board["id"])
    rendered = await world.admin.client.get(url)
    root = ElementTree.fromstring(rendered.content)
    assert value in list(root.itertext())
    assert b"example.org" not in rendered.content
    assert (await world.editor.client.get(url)).status_code == 404


async def test_the_sweeper_backfills_missing_previews(world: World, db: AsyncSession) -> None:
    board = await create(world.editor, world.general, level_rank=0)
    assert (await put_scene(world.editor, board, [rectangle("shape")])).status_code == 200
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name = 'whiteboards.render_preview'")
    )
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(board["id"]))
        .values(updated_at=datetime.now(UTC) - timedelta(minutes=10))
    )
    await db.commit()
    status = await world.viewer.client.get(f"/projects/{world.general}/whiteboards")
    [old] = status.json()
    assert old["preview_pending"]
    assert not old["has_preview"]

    await tasks.sweep_previews.func()

    queued = await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'whiteboards.render_preview'")
    )
    assert queued == {"whiteboard_id": board["id"]}
    await tasks.render_preview.func(whiteboard_id=board["id"])
    ready = (await world.viewer.client.get(f"/whiteboards/{board['id']}")).json()
    assert ready["has_preview"]
    assert not ready["preview_pending"]


async def test_stale_client_previews_are_rejected_and_empty_scenes_clear_previews(
    world: World,
) -> None:
    board = await create(world.editor, world.general, level_rank=0)
    url = f"/whiteboards/{board['id']}/preview"
    headers = {"Content-Type": "image/png"}
    scene = await put_scene(world.editor, board, [rectangle("shape")])
    params = preview_params(scene.json())
    saved = await world.editor.client.put(url, params=params, content=PNG, headers=headers)
    assert saved.status_code == 204
    await tasks.render_preview.func(whiteboard_id=board["id"])
    assert (await world.viewer.client.get(url)).content == PNG

    assert (await put_scene(world.editor, board, [])).status_code == 200
    empty = (await world.viewer.client.get(f"/whiteboards/{board['id']}")).json()
    assert empty["version"] > 0
    assert not empty["preview_pending"]
    stale = await world.editor.client.put(url, params=params, content=PNG, headers=headers)
    assert stale.status_code == 409
    await tasks.render_preview.func(whiteboard_id=board["id"])
    assert (await world.viewer.client.get(url, params={"outline": True})).status_code == 404


@pytest.mark.parametrize("change", ["position", "attachment"])
async def test_preview_rejects_old_scene_hash_even_with_current_version(
    world: World, change: str
) -> None:
    board = await create(world.editor, world.general, level_rank=0)
    url = f"/whiteboards/{board['id']}/preview"
    shape = rectangle("shape", version=2, versionNonce=11)
    image = {"type": "image", "id": "embedded", "fileId": "file"}
    file = (await upload_image(world.editor, board))["file"]
    original = (await put_scene(world.editor, board, [shape, image], {"file": file})).json()

    if change == "position":
        shape["x"] += 80
    else:
        file = (await upload_image(world.editor, board))["file"]
    current = (await put_scene(world.editor, board, [shape, image], {"file": file})).json()
    headers = {"Content-Type": "image/png"}
    stale = await world.editor.client.put(
        url,
        params={"version": current["version"], "scene_hash": original["scene_hash"]},
        content=PNG,
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "whiteboard.preview_conflict"
    assert (await world.viewer.client.get(url)).status_code == 404
    saved = await world.editor.client.put(
        url, params=preview_params(current), content=PNG, headers=headers
    )
    assert saved.status_code == 204
    assert (await world.viewer.client.get(url)).content == PNG


async def test_the_preview_is_stored_by_editors_and_served_to_readers(
    world: World, api: Api
) -> None:
    board = await create(world.owner, world.general, "Preview", level_rank=0)
    restricted = await create(world.owner, world.general, "Hidden", level_rank=20)
    url = f"/whiteboards/{board['id']}/preview"
    params = preview_params(
        (await world.editor.client.get(f"/whiteboards/{board['id']}/scene")).json()
    )

    assert (await world.viewer.client.get(url)).status_code == 404
    headers = {"Content-Type": "image/png"}
    assert (
        await world.editor.client.put(url, params={"version": 0}, content=PNG, headers=headers)
    ).status_code == 422
    png = await world.editor.client.put(url, params=params, content=PNG, headers=headers)
    assert png.status_code == 204
    served = await world.viewer.client.get(url)
    assert (served.status_code, served.content, served.headers["content-type"]) == (
        200,
        PNG,
        "image/png",
    )
    assert served.headers["x-content-type-options"] == "nosniff"
    assert (await world.editor.client.get(f"/whiteboards/{board['id']}")).json()[
        "has_preview"
    ] is True
    svg = await world.editor.client.put(
        url, params=params, content=SVG, headers={"Content-Type": "image/svg+xml"}
    )
    assert svg.status_code == 204
    assert (await world.viewer.client.get(url)).content == SVG

    assert (
        await world.viewer.client.put(url, params=params, content=PNG, headers=headers)
    ).status_code == 403
    assert (await world.outsider.client.get(url)).status_code == 404
    assert (await api.client().get(url)).status_code == 401
    assert (
        await world.editor.client.put(url, params=params, content=SVG, headers=headers)
    ).status_code == 422
    assert (
        await world.editor.client.put(
            url, params=params, content=b"<html>", headers={"Content-Type": "text/html"}
        )
    ).status_code == 415
    huge = PNG + b"\x00" * service.PREVIEW_MAX_BYTES
    assert (
        await world.editor.client.put(url, params=params, content=huge, headers=headers)
    ).status_code == 413
    # Another whiteboard's preview, above the clearance of the reader, is not found.
    hidden = f"/whiteboards/{restricted['id']}/preview"
    await world.admin.client.put(hidden, params=params, content=PNG, headers=headers)
    assert (await world.editor.client.get(hidden)).status_code == 404
    assert (await world.admin.client.get(hidden)).status_code == 200


# --- The memory mirror ------------------------------------------------------


async def test_the_memory_mirror_follows_the_whiteboard(world: World, db: AsyncSession) -> None:
    board = await create(world.editor, world.general, "Retro", level_rank=10)

    # From the start, so that the whiteboard can be found by its title.
    mirror = await mirror_of(db, board)
    assert mirror is not None
    assert (mirror.kind.value, mirror.source_type, mirror.item_type) == (
        "page",
        "whiteboard",
        "whiteboard",
    )
    assert (mirror.title, mirror.body, mirror.level_rank) == ("Retro", "", 10)
    assert str(mirror.project_id) == world.general

    await put_scene(
        world.editor,
        board,
        [
            label("a", "What went well", y=0),
            {"id": "f", "type": "frame", "name": "Sprint 12", "x": 0, "y": -9},
        ],
    )
    # The text is copied by a job, a little after the change; until then the mirror is as it was.
    jobs = await waiting_jobs(db)
    assert len(jobs) == 1
    assert jobs[0].queueing_lock == f"whiteboard-mirror:{board['id']}"
    assert jobs[0].scheduled_at > datetime.now(UTC) + timedelta(seconds=20)
    assert (await mirror_of(db, board)).body == ""
    state = await db.scalar(
        select(Whiteboard.mirror_state).where(Whiteboard.id == uuid.UUID(board["id"]))
    )
    assert state.value == "pending"

    await put_scene(
        world.editor, board, [label("a", "What went well", y=0), label("b", "What to fix", y=10)]
    )
    # One waiting job per whiteboard, however many changes.
    assert len(await waiting_jobs(db)) == 1

    await tasks.mirror.func(whiteboard_id=board["id"])
    await tasks.mirror.func(whiteboard_id=board["id"])

    assert (await mirror_of(db, board)).body == "What went well\nWhat to fix"
    state = await db.scalar(
        select(Whiteboard.mirror_state).where(Whiteboard.id == uuid.UUID(board["id"]))
    )
    assert state.value == "done"
    # Renaming updates the title at once.
    await world.editor.client.patch(f"/whiteboards/{board['id']}", json={"title": "Retro Q4"})
    assert (await mirror_of(db, board)).title == "Retro Q4"


async def test_a_pending_mirror_is_swept_when_its_job_was_lost(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Lost job")
    await put_scene(world.editor, board, [label("a", "Do not lose me")])
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    assert await tasks.sweep_mirrors.func() is None
    assert await waiting_jobs(db) == []
    # Not stale yet: the sweeper leaves it for its job.
    await db.execute(
        update(Whiteboard).values(mirror_requested_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db.commit()
    await tasks.sweep_mirrors.func()

    assert len(await waiting_jobs(db)) == 1
    await tasks.mirror.func(whiteboard_id=board["id"])
    assert (await mirror_of(db, board)).body == "Do not lose me"


async def test_a_trashed_whiteboard_is_not_mirrored_until_it_is_restored(
    world: World, db: AsyncSession
) -> None:
    board = await create(world.editor, world.general, "Draft")
    await put_scene(world.editor, board, [label("a", "Written before the trash")])
    await world.editor.client.delete(f"/whiteboards/{board['id']}")

    await tasks.mirror.func(whiteboard_id=board["id"])

    assert (await mirror_of(db, board)).trashed_at is not None
    await world.editor.client.post(f"/whiteboards/{board['id']}/restore")
    mirror = await mirror_of(db, board)
    assert mirror.trashed_at is None
    assert mirror.body == "Written before the trash"


async def test_moving_a_whiteboard_into_a_wider_project_is_confirmed(
    api: Api, world: World
) -> None:
    board = await create(world.owner, world.secret, "Roadmap", level_rank=0)
    url = f"/whiteboards/{board['id']}/move"
    preview = await world.owner.client.post(
        url, json={"project_id": world.general, "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    change = preview.json()["move_change"]
    # The editor and the viewer gain access; the owner and the admin already have it.
    assert (change["gained_total"], change["items"], change["widening"]) == (2, 1, True)
    assert preview.json()["project_id"] == world.secret

    refused = await world.owner.client.post(url, json={"project_id": world.general})
    assert (refused.status_code, refused.json()["code"]) == (
        409,
        "whiteboard.widening_confirmation_required",
    )
    assert refused.json()["params"]["move_change"] == change
    token, _ = await api.token(world.owner)
    through_token = await token.post(
        url, json={"project_id": world.general, "confirm_widening": True}
    )
    assert through_token.json()["code"] == "auth.session_required"
    assert (await world.viewer.client.get(f"/whiteboards/{board['id']}")).status_code == 404

    moved = await world.owner.client.post(
        url, json={"project_id": world.general, "confirm_widening": True}
    )
    assert (moved.status_code, moved.json()["project_id"]) == (200, world.general), moved.text
    assert (await world.viewer.client.get(f"/whiteboards/{board['id']}")).status_code == 200
    back = await token.post(url, json={"project_id": world.secret})
    assert (back.status_code, back.json()["move_change"]["widening"]) == (200, False)


async def test_whiteboard_move_receipt_restores_its_parent(world: World) -> None:
    actor = world.editor
    parent = await actor.client.post(f"/projects/{world.general}/pages", json={"title": "Notes"})
    assert parent.status_code == 201
    parent_id = parent.json()["id"]
    board = await create(actor, world.general, parent_page_id=parent_id)
    url = f"/whiteboards/{board['id']}/move"
    moved = await actor.client.post(url, json={"remember": True})
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_page_id"] is None
    undo = {"undo_token": moved.json()["undo_token"]}
    restored = await actor.client.post(url, json=undo)
    assert restored.status_code == 200, restored.text
    assert restored.json()["parent_page_id"] == parent_id
    assert (await actor.client.post(url, json=undo)).status_code == 409
