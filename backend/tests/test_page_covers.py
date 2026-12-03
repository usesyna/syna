"""The cover of a doc page or a row: a built-in colour or an image, an attachment of the page.

Acme's General project has the default level 10: owner (everything), admin (20), editor (10),
viewer (0).
"""

import asyncio
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.db import SessionLocal
from syna.exports import tasks as export_tasks
from syna.pages import service
from syna.pages.models import Page
from syna.sharing.limits import public_limiter
from syna.storage import service as storage
from syna.storage.models import Attachment

from .conftest import Actor, Api, World, wait_for_waiters
from .database_support import create_database, create_row, get_row, run_query
from .test_pages import create
from .test_sharing import allow, publish, read

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"


@pytest.fixture(autouse=True)
def _storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    public_limiter.clear()
    yield
    public_limiter.clear()


async def cover_of(actor: Actor, page_id: str) -> dict | None:
    response = await actor.client.get(f"/pages/{page_id}")
    assert response.status_code == 200, response.text
    return response.json()["cover"]


async def set_image(
    actor: Actor,
    page_id: str,
    data: bytes = PNG,
    content_type: str = "image/png",
    expect: int = 200,
) -> dict:
    response = await actor.client.post(
        f"/pages/{page_id}/cover", files={"file": ("cover.png", data, content_type)}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def attachment_status(actor: Actor, attachment_id: str) -> int:
    return (await actor.client.get(f"/attachments/{attachment_id}/content")).status_code


async def patch(actor: Actor, page_id: str, expect: int = 200, **body) -> dict:
    response = await actor.client.patch(f"/pages/{page_id}", json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def test_a_page_has_no_cover_until_an_editor_picks_one(world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    assert page["cover"] is None

    picked = await patch(world.editor, page["id"], cover={"token": "pine"})
    assert picked["cover"] == {
        "kind": "token",
        "attachment_id": None,
        "token": "pine",
        "offset": 50,
    }
    assert (await cover_of(world.viewer, page["id"]))["token"] == "pine"
    # The cover is part of the page, not of its tree node.
    roots = (await world.viewer.client.get(f"/projects/{world.general}/pages")).json()
    assert "cover" not in roots[0]

    assert (await patch(world.viewer, page["id"], 403, cover={"token": "rose"}))["code"]
    assert (await patch(world.editor, page["id"], cover=None))["cover"] is None
    # Removing nothing changes nothing.
    assert (await patch(world.editor, page["id"], cover=None))["cover"] is None


async def test_the_cover_is_validated(world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    for bad in ({"token": "neon"}, {"token": "pine", "offset": 10}, {}, {"offset": 101}):
        await patch(world.editor, page["id"], 422, cover=bad)
    # There is no image to move.
    refused = await patch(world.editor, page["id"], 409, cover={"offset": 10})
    assert refused["detail"] == "Only the image of a cover can be moved"

    for kind in ("database", "whiteboard"):
        other = await create(world.editor, world.general, kind, kind=kind, level_rank=0)
        refused = await patch(world.editor, other["id"], 409, cover={"token": "pine"})
        assert refused["code"] == "page.cover_unsupported"
        assert (await set_image(world.editor, other["id"], expect=409))["code"] == (
            "page.cover_unsupported"
        )
        # Nothing to remove there.
        assert (await patch(world.editor, other["id"], cover=None))["cover"] is None


async def test_a_database_row_has_a_cover_that_its_readers_see_in_the_rows(
    world: World,
) -> None:
    database = await create_database(world.editor, world.general, level_rank=0)
    row = await create_row(world.editor, database, "Launch", level_rank=0)
    assert row["cover"] is None
    picked = await patch(world.editor, row["id"], cover={"token": "pine"})
    assert picked["cover"]["token"] == "pine"
    cover = (await set_image(world.editor, row["id"]))["cover"]
    attachment = (await world.viewer.client.get(f"/attachments/{cover['attachment_id']}")).json()
    assert (attachment["project_id"], attachment["level_rank"]) == (world.general, 0)
    await patch(world.editor, row["id"], cover={"offset": 30})

    expected = {"kind": "image", "attachment_id": cover["attachment_id"], "token": None}
    [listed] = (await run_query(world.viewer, database))["rows"]
    assert listed["cover"] == {**expected, "offset": 30}
    assert (await get_row(world.viewer, row))["cover"] == listed["cover"]
    assert await attachment_status(world.viewer, cover["attachment_id"]) == 200

    # A row above a reader: neither the row nor the image of its cover reach them.
    secret = await create_row(world.editor, database, "Secret", level_rank=10)
    hidden = (await set_image(world.editor, secret["id"]))["cover"]["attachment_id"]
    rows = (await run_query(world.viewer, database))["rows"]
    assert [shown["title"] for shown in rows] == ["Launch"]
    assert await attachment_status(world.viewer, hidden) == 404
    assert await attachment_status(world.editor, hidden) == 200

    # A copy of the row has its own copy of the image.
    copied = await world.editor.client.post(f"/database-rows/{row['id']}/duplicate")
    assert copied.status_code == 201, copied.text
    copy = copied.json()["cover"]
    assert (copy["kind"], copy["offset"]) == ("image", 30)
    assert copy["attachment_id"] != cover["attachment_id"]
    assert await attachment_status(world.viewer, copy["attachment_id"]) == 200

    assert (await patch(world.editor, row["id"], cover=None))["cover"] is None
    assert await attachment_status(world.editor, cover["attachment_id"]) == 404
    assert (await get_row(world.viewer, row))["cover"] is None


async def test_an_image_cover_is_an_attachment_of_the_page_that_readers_open(
    world: World,
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    shown = await set_image(world.editor, page["id"])
    cover = shown["cover"]
    assert (cover["kind"], cover["token"], cover["offset"]) == ("image", None, 50)

    # It is stored in the project, at the level of the page, and read like any attachment.
    attachment = (await world.viewer.client.get(f"/attachments/{cover['attachment_id']}")).json()
    assert (attachment["project_id"], attachment["level_rank"]) == (world.general, 0)
    assert attachment["content_type"] == "image/png"
    downloaded = await world.viewer.client.get(f"/attachments/{cover['attachment_id']}/content")
    assert downloaded.content == PNG

    moved = await patch(world.editor, page["id"], cover={"offset": 80})
    assert moved["cover"]["offset"] == 80
    assert moved["cover"]["attachment_id"] == cover["attachment_id"]
    # A built-in colour replaces the image, which goes away.
    colour = await patch(world.editor, page["id"], cover={"token": "clay"})
    assert (colour["cover"]["token"], colour["cover"]["offset"]) == ("clay", 50)
    assert await attachment_status(world.owner, cover["attachment_id"]) == 404


async def test_only_png_jpeg_gif_and_webp_images_are_covers(world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    for kind in ("image/svg+xml", "text/html", "application/pdf", "application/octet-stream"):
        refused = await set_image(world.editor, page["id"], b"<svg/>", kind, expect=415)
        assert refused["code"] == "page.cover_not_image"
    for kind in ("image/jpeg", "image/gif", "image/webp", "image/png"):
        await set_image(world.editor, page["id"], PNG, kind)
    assert (await world.editor.client.post(f"/pages/{page['id']}/cover")).status_code == 422
    await set_image(world.viewer, page["id"], expect=403)
    assert await cover_of(world.editor, page["id"]) is not None


async def test_a_new_image_replaces_the_old_one_and_removing_the_cover_deletes_it(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    first = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    second = (await set_image(world.editor, page["id"], PNG + b"2"))["cover"]["attachment_id"]
    assert first != second
    assert await attachment_status(world.owner, first) == 404
    assert await attachment_status(world.owner, second) == 200

    removed = await patch(world.editor, page["id"], cover=None)
    assert removed["cover"] is None
    assert await attachment_status(world.owner, second) == 404
    # The files are deleted by the storage job, which this run is not waiting for.
    gone = await db.scalars(select(Attachment.id).where(Attachment.trashed_at.is_not(None)))
    assert {str(i) for i in gone} == {first, second}


async def test_the_image_follows_the_page_into_the_trash_and_out_of_it(world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    child = await create(world.editor, world.general, "Child", parent_id=page["id"], level_rank=0)
    top = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    below = (await set_image(world.editor, child["id"]))["cover"]["attachment_id"]
    # A file trashed on its own before is not brought back with the page.
    other = await create(world.editor, world.general, "Other", level_rank=0)
    separate = (await set_image(world.editor, other["id"]))["cover"]["attachment_id"]
    await world.editor.client.delete(f"/attachments/{separate}")

    await world.editor.client.delete(f"/pages/{page['id']}")
    assert [await attachment_status(world.owner, i) for i in (top, below)] == [404, 404]
    await world.editor.client.post(f"/pages/{page['id']}/restore")
    assert [await attachment_status(world.owner, i) for i in (top, below, separate)] == [
        200,
        200,
        404,
    ]


async def test_purging_the_page_deletes_the_image(db: AsyncSession, world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    child = await create(world.editor, world.general, "Child", parent_id=page["id"], level_rank=0)
    top = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    below = (await set_image(world.editor, child["id"]))["cover"]["attachment_id"]
    await world.editor.client.delete(f"/pages/{page['id']}")
    purged = await world.admin.client.post(f"/pages/{page['id']}/purge")
    assert purged.status_code == 204

    # Hidden at once, deleted for good by the storage job.
    assert [await attachment_status(world.owner, i) for i in (top, below)] == [404, 404]
    assert (await storage.purge_trashed(db)).deleted == 2
    await db.commit()
    assert not (await db.scalars(select(Attachment.id))).all()


async def test_the_trash_job_deletes_the_images_of_expired_pages(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    child = await create(world.editor, world.general, "Child", parent_id=page["id"], level_rank=0)
    await set_image(world.editor, page["id"])
    await set_image(world.editor, child["id"])
    await world.editor.client.delete(f"/pages/{page['id']}")
    long_ago = datetime.now(UTC) - timedelta(days=60)
    await db.execute(update(Page).values(trashed_at=long_ago))
    await db.commit()

    assert await service.purge_expired_trash(db) == 2
    await db.commit()
    assert (await storage.purge_trashed(db)).deleted == 2
    await db.commit()
    assert not (await db.scalars(select(Attachment.id))).all()


async def test_the_image_follows_the_project_and_the_level_of_its_page(world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    child = await create(world.editor, world.general, "Child", parent_id=page["id"], level_rank=0)
    top = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    below = (await set_image(world.editor, child["id"]))["cover"]["attachment_id"]

    async def where(attachment_id: str) -> tuple[str, int]:
        found = (await world.owner.client.get(f"/attachments/{attachment_id}")).json()
        return found["project_id"], found["level_rank"]

    # Raising the page raises the covers of its sub-pages with it.
    raised = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 20, "confirm_lowering": False}
    )
    assert raised.status_code == 200, raised.text
    assert [await where(i) for i in (top, below)] == [(world.general, 20)] * 2
    assert await attachment_status(world.editor, top) == 404
    assert await attachment_status(world.admin, top) == 200
    # Lowering it brings the image down to its level, so the people who read the page see it.
    await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert (await where(top))[1] == 0
    assert await attachment_status(world.viewer, top) == 200

    moved = await world.owner.client.post(
        f"/pages/{page['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    # The sub-page stays as confidential as it was raised to, and its image with it.
    assert [await where(i) for i in (top, below)] == [(world.secret, 0), (world.secret, 20)]


async def test_changing_a_cover_is_audited_without_its_content(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    await patch(world.editor, page["id"], cover={"token": "ochre"})
    await set_image(world.editor, page["id"])
    await patch(world.editor, page["id"], cover={"offset": 10})
    await patch(world.editor, page["id"], cover=None)
    await patch(world.editor, page["id"], cover=None)

    events = await api.audit(world.owner, world.acme, action="page.change_cover")
    assert [event["metadata"] for event in reversed(events)] == [
        {"from": None, "to": "token", "token": "ochre"},
        {"from": "token", "to": "image"},
        {"from": "image", "to": "image"},
        {"from": "image", "to": None},
    ]
    assert {event["actor"]["user_id"] for event in events} == {str(world.editor.id)}
    assert all(event["target_id"] == page["id"] for event in events)


async def test_a_public_link_shows_the_cover_of_the_pages_it_serves(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await create(world.owner, world.general, "Root", level_rank=0)
    child = await create(world.owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    image = (await set_image(world.owner, root["id"]))["cover"]["attachment_id"]
    await patch(world.owner, child["id"], cover={"token": "slate"})
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    shown = (await read(anonymous, token)).json()["cover"]
    assert shown == {
        "token": None,
        "url": f"/api/v1/public/shares/{token}/attachments/{image}",
        "offset": 50,
    }
    assert (await anonymous.get(shown["url"].removeprefix("/api/v1"))).content == PNG
    served = (await read(anonymous, token, f"/pages/{child['id']}")).json()["cover"]
    assert served == {"token": "slate", "url": None, "offset": 50}

    # An image added after the confirmation waits for a new one, and shows as no cover.
    later = (await set_image(world.owner, root["id"], PNG + b"2"))["cover"]["attachment_id"]
    assert (await read(anonymous, token)).json()["cover"] is None
    assert (await anonymous.get(f"/public/shares/{token}/attachments/{later}")).status_code == 404


async def test_a_page_without_a_cover_has_none_in_its_public_form(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await create(world.owner, world.general, "Root", level_rank=0)
    token = (await publish(world.editor, root["id"]))["link"]["token"]
    assert (await read(anonymous, token)).json()["cover"] is None


async def test_an_export_names_the_cover_of_each_page(
    api: Api, world: World, tmp_path: Path
) -> None:
    coloured = await create(world.owner, world.general, "Coloured", level_rank=0)
    pictured = await create(world.owner, world.general, "Pictured", level_rank=0)
    plain = await create(world.owner, world.general, "Plain", level_rank=0)
    await patch(world.owner, coloured["id"], cover={"token": "indigo"})
    image = (await set_image(world.owner, pictured["id"]))["cover"]["attachment_id"]
    await patch(world.owner, pictured["id"], cover={"offset": 25})

    response = await world.owner.client.post(f"/workspaces/{world.acme}/exports", json={})
    assert response.status_code == 201, response.text
    await export_tasks.build_export.func(export_id=response.json()["id"])
    download = await world.owner.client.get(f"/exports/{response.json()['id']}/download")
    archive = zipfile.ZipFile(io.BytesIO(download.content))

    def front_matter(title: str) -> dict[str, str]:
        text = archive.read(f"pages/general/{title}.md").decode().split("---")[1]
        return dict(line.split(": ", 1) for line in text.strip().splitlines())

    assert json.loads(front_matter("Coloured")["cover"]) == "indigo"
    assert json.loads(front_matter("Pictured")["cover"]) == f"attachments/{image}/cover.png"
    assert json.loads(front_matter("Pictured")["cover_offset"]) == 25
    assert "cover" not in front_matter("Plain")
    assert archive.read(f"attachments/{image}/cover.png") == PNG
    assert plain


async def test_clearing_an_expired_cover_and_the_purge_do_not_deadlock(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    attachment_id = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    long_ago = datetime.now(UTC) - timedelta(days=60)
    await db.execute(update(Attachment).values(trashed_at=long_ago))
    await db.commit()

    async with SessionLocal() as clearing, SessionLocal() as purging:
        row = await clearing.get(Page, uuid.UUID(page["id"]))
        await service._lock_cover(clearing, row)
        purge = asyncio.create_task(storage.purge_trashed(purging))
        # Let the purge reach the page lock this transaction holds.
        await wait_for_waiters(1)
        await service._change_cover(clearing, row, None)
        await clearing.commit()
        assert (await asyncio.wait_for(purge, 10)).deleted == 1
        await purging.commit()

    assert not (await db.scalars(select(Attachment.id))).all()
    assert (await world.editor.client.get(f"/pages/{page['id']}")).json()["cover"] is None
    assert attachment_id


async def test_a_locked_attachment_does_not_hide_the_ones_behind_it(
    db: AsyncSession, world: World
) -> None:
    for title in ("One", "Two", "Three"):
        page = await create(world.editor, world.general, title, level_rank=0)
        await set_image(world.editor, page["id"])
    long_ago = datetime.now(UTC) - timedelta(days=60)
    await db.execute(update(Attachment).values(trashed_at=long_ago))
    await db.commit()
    first = (
        await db.scalars(select(Attachment.id).order_by(Attachment.trashed_at, Attachment.id))
    ).first()

    async with SessionLocal() as holding, SessionLocal() as purging:
        await holding.execute(select(Attachment.id).where(Attachment.id == first).with_for_update())
        deleted, cursor = 0, None
        while True:
            batch = await storage.purge_trashed(purging, limit=2, after=cursor)
            deleted += batch.deleted
            cursor = batch.cursor
            if batch.scanned < 2:
                break
        await purging.commit()

    assert deleted == 2
    assert (await db.scalars(select(Attachment.id))).all() == [first]
