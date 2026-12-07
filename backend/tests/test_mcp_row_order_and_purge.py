"""Manual row placement and permanent removal use the database and page services."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page

from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import call, connect, ok
from .test_mcp import token
from .test_mcp_databases import mcp_writes
from .test_whiteboards_nesting import page


async def test_move_row_and_atomic_purge(api: Api, world: World) -> None:
    db = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    a, b = [await create_row(world.editor, db, name) for name in ("A", "B")]
    batch = {"database_id": db["id"], "row_ids": [a["id"], b["id"]]}
    async with connect(await token(api, world.editor)) as client:
        await ok(client, "move_row", row_id=b["id"], before_id=a["id"])
        found = await ok(client, "query_database", database_id=db["id"])
        assert [row["id"] for row in found.data["rows"]] == [b["id"], a["id"]]
        await ok(client, "move_row", row_id=b["id"])
        await ok(client, "trash_rows", database_id=db["id"], row_ids=[a["id"]])
        assert (await call(client, "purge_rows", **batch)).error[
            "code"
        ] == "permission.role_required"
    async with connect(await token(api, world.admin)) as client:
        assert (await call(client, "purge_rows", **batch)).is_error
        assert (await ok(client, "get_row", row_id=a["id"])).data["row"]["in_trash"]
        await ok(client, "trash_rows", database_id=db["id"], row_ids=[b["id"]])
        await ok(client, "purge_rows", **batch)
        for row in (a, b):
            assert (await call(client, "get_row", row_id=row["id"])).is_error
    assert len(await mcp_writes(api, world, "move_row")) == 2
    assert len(await mcp_writes(api, world, "purge_rows")) == 1


async def test_only_admin_can_purge_a_visible_trashed_page(api: Api, world: World) -> None:
    parent = await page(world.editor, world.general, "Parent", level_rank=10)
    child = await page(world.editor, world.general, "Child", level_rank=10, parent_id=parent["id"])
    ref = {"id": parent["id"]}
    async with connect(await token(api, world.admin)) as admin:
        assert (await call(admin, "purge_page", **ref)).is_error
        await ok(admin, "trash_page", **ref)
        assert (await call(admin, "purge_page", id=child["id"])).error["code"] == "request.conflict"
    async with connect(await token(api, world.editor)) as editor:
        assert (await call(editor, "purge_page", **ref)).error["code"] == "permission.role_required"
    async with connect(await token(api, world.admin, max_level_rank=0)) as limited:
        assert (await call(limited, "purge_page", **ref)).is_error
    async with connect(await token(api, world.admin)) as admin:
        assert (await ok(admin, "purge_page", **ref)).data["purged_pages"] == 2
    assert (await world.admin.client.get(f"/pages/{child['id']}")).status_code == 404
    assert len(await mcp_writes(api, world, "purge_page")) == 1


async def test_purge_keeps_a_live_descendant_of_a_trashed_root(
    api: Api, world: World, db: AsyncSession
) -> None:
    root = await page(world.admin, world.general, "Folder", level_rank=0)
    child = await page(world.admin, world.general, "Draft", level_rank=0, parent_id=root["id"])
    async with connect(await token(api, world.admin)) as client:
        await ok(client, "trash_page", id=root["id"])
        # A mixed tree: the live child must not be deleted by the root's cascade.
        await db.execute(
            update(Page).where(Page.id == uuid.UUID(child["id"])).values(trashed_at=None)
        )
        await db.commit()
        assert (await call(client, "purge_page", id=root["id"])).error["code"] == "request.conflict"
    assert (await world.admin.client.get(f"/pages/{child['id']}")).status_code == 200
    assert not await mcp_writes(api, world, "purge_page")


async def test_only_rows_trashed_independently_can_be_purged(api: Api, world: World) -> None:
    database = await create_database(world.admin, world.general, "Tasks", level_rank=0)
    first, second = [await create_row(world.admin, database, name) for name in ("First", "Second")]
    async with connect(await token(api, world.admin)) as admin:
        args = {"database_id": database["id"]}
        await ok(admin, "trash_rows", **args, row_ids=[first["id"]])
        await ok(admin, "trash_page", id=database["id"])
        refused = await call(admin, "purge_rows", **args, row_ids=[first["id"], second["id"]])
        assert refused.error["code"] == "request.conflict"
        await ok(admin, "purge_rows", **args, row_ids=[first["id"]])
        assert (await ok(admin, "purge_page", id=database["id"])).data["purged_pages"] == 2
