"""Files and pages of who never brought anything in from another product keep their readers."""

import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.storage.models import Attachment

from .conftest import World
from .documents import PNG, make_zip
from .test_imports import blocks, children, content, run_import, storage_dir
from .test_private_pages import change, tree_sharing_clearance

__all__ = ["storage_dir", "tree_sharing_clearance"]


async def _image(world: World) -> tuple[str, str]:
    """A page of an imported folder, and the address of its picture."""
    vault = make_zip({"Vault/Plan.md": "See ![[plan.png]]", "Vault/plan.png": PNG})
    result = await run_import(world.admin, world.general, vault, name="vault.zip")
    page_id = (await children(world.admin, result["root_page_id"]))["Plan"]
    [image] = [b for b in blocks(await content(world.admin, page_id)) if b["type"] == "image"]
    return page_id, image["attrs"]["url"].removeprefix("/api/v1")


async def _page(world: World, title: str, **more: str) -> str:
    made = await world.admin.client.post(
        f"/projects/{world.general}/pages", json={"title": title, **more}
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


@pytest.mark.usefixtures("storage_dir")
async def test_moving_any_page_leaves_an_imported_file_to_its_readers(
    world: World, db: AsyncSession
) -> None:
    _, url = await _image(world)
    # As when only a row that some people read still shows it.
    kept = await audiences.create_audience(
        db, uuid.UUID(world.acme), {world.admin.id}, page_owner_id=None
    )
    file_id = uuid.UUID(url.split("/")[2])
    await db.execute(update(Attachment).where(Attachment.id == file_id).values(audience_id=kept.id))
    await db.commit()
    first, second = await _page(world, "One"), await _page(world, "Two")
    moved = await world.admin.client.post(f"/pages/{second}/move", json={"parent_id": first})
    assert moved.status_code == 200, moved.text
    assert (await world.editor.client.get(url)).status_code == 404
    assert (await world.admin.client.get(url)).status_code == 200


@pytest.mark.usefixtures("storage_dir", "tree_sharing_clearance")
async def test_an_imported_page_with_files_is_not_made_private(world: World) -> None:
    page_id, url = await _image(world)
    copied = await world.admin.client.post(f"/pages/{page_id}/duplicate")
    assert copied.status_code in (200, 201), copied.text
    refused = await change(world.admin, {"id": page_id}, "self", expect=409)
    assert refused["code"] == "page.private_files"
    assert (await world.editor.client.get(url)).status_code == 200


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_a_private_page_goes_in_no_other_with_the_same_readers(
    world: World, db: AsyncSession
) -> None:
    outer, inner = await _page(world, "Outer"), await _page(world, "Inner")
    for page_id in (outer, inner):
        await change(world.admin, {"id": page_id}, "author")
        await change(world.admin, {"id": page_id}, "members", members=[world.editor])
    refused = await world.admin.client.post(f"/pages/{inner}/move", json={"parent_id": outer})
    assert (refused.status_code, refused.json()["code"]) == (409, "page.private_parent")
