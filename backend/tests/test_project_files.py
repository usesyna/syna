"""The files of a project: upload batches, usage in pages, lenses, trash and restore."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.memory.models import MemoryItem
from syna.pages import references
from syna.pages.models import PageReference, ReferenceTarget
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .test_whiteboards_embedding import page, paragraph, store


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def upload(
    client, project_id: str, *files: tuple[str, bytes], expect: int = 201, **data: str
) -> list[dict]:
    response = await client.post(
        f"/projects/{project_id}/files",
        files=[("files", (name, content, "text/plain")) for name, content in files],
        data=data,
    )
    assert response.status_code == expect, response.text
    return response.json()


async def paste(actor: Actor, project_id: str, name: str, content: bytes, **data: str) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/attachments",
        files={"file": (name, content, "text/plain")},
        data=data,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def batch_of(db: AsyncSession, attachment_id: str) -> uuid.UUID | None:
    return await db.scalar(
        select(Attachment.upload_batch_id).where(Attachment.id == uuid.UUID(attachment_id))
    )


def shows(attachment_id: str, block: str = "file") -> dict:
    """The block the editor writes for a file of the page."""
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {"type": block, "attrs": {"url": f"/api/v1/attachments/{attachment_id}/content"}}
        ],
    }


# --- Upload batches ---------------------------------------------------------


async def test_uploads_of_one_uploader_within_ninety_seconds_form_one_batch(
    api: Api, world: World, db: AsyncSession
) -> None:
    first = await upload(world.editor.client, world.general, ("a.txt", b"a"), ("b.txt", b"b"))
    second = await upload(world.editor.client, world.general, ("c.txt", b"c"))
    pasted = await paste(world.editor, world.general, "d.txt", b"d")
    agent, created = await api.token(world.editor)
    by_agent = await upload(agent, world.general, ("e.txt", b"e"))

    batch = await batch_of(db, first[0]["attachment_id"])
    assert batch is not None
    for attachment_id in (first[1]["attachment_id"], second[0]["attachment_id"], pasted["id"]):
        assert await batch_of(db, attachment_id) == batch
    stored = await db.get_one(Attachment, uuid.UUID(by_agent[0]["attachment_id"]))
    assert stored.upload_batch_id not in (None, batch)
    assert str(stored.created_by_token_id) == created["id"]

    await db.execute(text("UPDATE attachments SET created_at = now() - interval '91 seconds'"))
    await db.commit()
    later = await upload(world.editor.client, world.general, ("f.txt", b"f"))
    assert await batch_of(db, later[0]["attachment_id"]) not in (None, batch)


async def test_a_client_batch_id_groups_requests_of_its_uploader_only(
    api: Api, world: World, db: AsyncSession
) -> None:
    chosen = str(uuid.uuid4())
    one = await upload(world.editor.client, world.general, ("a.txt", b"a"), upload_batch_id=chosen)
    await db.execute(text("UPDATE attachments SET created_at = now() - interval '1 hour'"))
    await db.commit()
    two = await upload(world.editor.client, world.general, ("b.txt", b"b"), upload_batch_id=chosen)
    for created in (one, two):
        assert str(await batch_of(db, created[0]["attachment_id"])) == chosen

    ops = (await api.create_project(world.owner, world.acme, "Ops"))["id"]
    for client, project in ((world.admin.client, world.general), (world.editor.client, ops)):
        refused = await upload(client, project, ("c.txt", b"c"), expect=422, upload_batch_id=chosen)
        assert refused["code"] == "file.batch_invalid"
    assert await db.scalar(select(text("count(*)")).select_from(Attachment)) == 2


# --- Usage in pages ---------------------------------------------------------


async def test_pages_refer_to_the_files_they_show_and_link_back_per_reader(
    world: World, db: AsyncSession
) -> None:
    pasted = await paste(world.editor, world.general, "shot.png", b"png")
    [uploaded] = await upload(world.editor.client, world.general, ("notes.txt", b"notes"))
    open_page = await page(world.editor, world.general, "Release", level_rank=10)
    board = await page(world.owner, world.general, "Board minutes", level_rank=20)
    await store(
        open_page["id"],
        paragraph("Screens"),
        shows(pasted["id"], "image"),
        shows(uploaded["attachment_id"]),
    )
    await store(board["id"], shows(pasted["id"]))

    stored = await db.scalars(
        select(PageReference.target_id).where(
            PageReference.page_id == uuid.UUID(open_page["id"]),
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
        )
    )
    assert {str(i) for i in stored} == {pasted["id"], uploaded["attachment_id"]}

    attachment = await db.get_one(Attachment, uuid.UUID(pasted["id"]))
    item = await db.get_one(MemoryItem, uuid.UUID(uploaded["item"]["id"]))
    for reader, titles in (
        (world.editor, ["Release"]),
        (world.admin, ["Board minutes", "Release"]),
    ):
        found = await references.backlinks_of(db, reader.principal, attachment)
        assert sorted(p.title for p in found) == titles
        found = await references.backlinks_of(db, reader.principal, item)
        assert [p.title for p in found] == ["Release"]
    assert await references.backlinks_of(db, world.outsider.principal, attachment) == []
