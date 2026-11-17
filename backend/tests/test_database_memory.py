"""Databases and rows in the memory: mirrored like every page, found by search at their level."""

import importlib.util
import uuid
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import engine
from syna.memory import service as memory
from syna.pages import tasks
from syna.pages.models import Page

from .conftest import BACKEND_DIR, World
from .database_support import add_property, create_database, create_row, update_row
from .search_support import search, titles


async def sync_marked(db: AsyncSession) -> None:
    """Run the mirror job of every marked page, as the worker and the sweeper would."""
    marked = await db.scalars(select(Page.id).where(Page.memory_sync_requested_at.is_not(None)))
    ids = list(marked)
    await db.rollback()
    for page_id in ids:
        await tasks.sync_memory.func(page_id=str(page_id))


async def test_rows_are_found_by_their_values_at_their_level(
    db: AsyncSession, world: World
) -> None:
    database = await create_database(
        world.editor, world.general, "Suppliers", description="Who sells us parsley"
    )
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "Acme Farms")
    await update_row(world.editor, row, {notes["id"]: "organic watercress"})
    await sync_marked(db)

    found = await search(world.editor.client, "watercress")
    assert titles(found) == ["Acme Farms"]
    assert found["hits"][0]["kind"] == "page"
    assert titles(await search(world.editor.client, "parsley")) == ["Suppliers"]
    # The row is at the level of its database: below it, nobody finds the values.
    assert titles(await search(world.viewer.client, "watercress")) == []

    # Renaming a property changes the text of every row.
    renamed = await world.editor.client.patch(
        f"/databases/{database['id']}/properties/{notes['id']}", json={"name": "Remarks"}
    )
    assert renamed.status_code == 200, renamed.text
    await sync_marked(db)
    hit = (await search(world.editor.client, "watercress"))["hits"][0]
    assert "Remarks: organic watercress" in "".join(part["text"] for part in hit["snippet"])


def _rebuild_row_mirrors(connection: Connection) -> None:
    """Run the migration that marks every row for a new mirror."""
    path = next(Path(BACKEND_DIR, "migrations", "versions").glob("*_rebuild_row_mirrors.py"))
    spec = importlib.util.spec_from_file_location("rebuild_row_mirrors", path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()


async def test_a_row_mirror_never_keeps_what_it_reads_from_other_rows(
    db: AsyncSession, world: World
) -> None:
    owner, viewer = world.owner, world.viewer.client
    companies = await create_database(owner, world.general, "Companies", level_rank=0)
    codename = await add_property(owner, companies, "Codename", "text")
    globex = await create_row(owner, companies, "Globex", values={codename["id"]: "bluefalcon"})
    deals = await create_database(owner, world.general, "Deals", level_rank=0)
    company = await add_property(owner, deals, "Company", "relation", database_id=companies["id"])
    await add_property(
        owner,
        deals,
        "Codenames",
        "rollup",
        relation_property_id=company["id"],
        target_property_id=codename["id"],
        function="show_original",
    )
    await add_property(owner, deals, "Label", "formula", expression='format(prop("Codenames"))')
    notes = await add_property(owner, deals, "Notes", "text")
    deal = await create_row(
        owner,
        deals,
        "Quarterly review",
        values={company["id"]: [globex["id"]], notes["id"]: "watercress"},
    )
    await sync_marked(db)
    assert titles(await search(viewer, "watercress")) == ["Quarterly review"]
    assert titles(await search(viewer, "bluefalcon")) == ["Globex"]

    raised = await owner.client.put(f"/pages/{globex['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    await sync_marked(db)
    for word in ("bluefalcon", "Globex"):
        assert titles(await search(viewer, word)) == []

    # A mirror written while rows still carried the content of related rows is rebuilt.
    await memory.mirror_page(
        db,
        page_id=uuid.UUID(deal["id"]),
        project_id=uuid.UUID(world.general),
        level_rank=0,
        title="Quarterly review",
        body="Quarterly review\nCompany: Globex\nCodenames: bluefalcon",
    )
    await db.commit()
    assert titles(await search(viewer, "bluefalcon")) == ["Quarterly review"]
    async with engine.begin() as connection:
        await connection.run_sync(_rebuild_row_mirrors)
    await sync_marked(db)
    for word in ("bluefalcon", "Globex"):
        assert titles(await search(viewer, word)) == []
    assert titles(await search(viewer, "watercress")) == ["Quarterly review"]


async def test_the_generic_page_endpoints_keep_rows_in_their_database(world: World) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    row = await create_row(world.editor, database, "Write the plan")
    doc = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "Notes", "kind": "doc"}
    )
    doc_id = doc.json()["id"]

    def pages(path: str = "") -> str:
        return f"/projects/{world.general}/pages{path}"

    refused = {
        "row at the root": await world.editor.client.post(
            pages(), json={"title": "Loose", "kind": "row"}
        ),
        "row under a doc": await world.editor.client.post(
            pages(), json={"title": "Loose", "kind": "row", "parent_id": doc_id}
        ),
        "doc in a database": await world.editor.client.post(
            pages(), json={"title": "Stray", "kind": "doc", "parent_id": database["id"]}
        ),
        "row moved out": await world.editor.client.post(
            f"/pages/{row['id']}/move", json={"parent_id": doc_id}
        ),
        "doc moved in": await world.editor.client.post(
            f"/pages/{doc_id}/move", json={"parent_id": database["id"]}
        ),
    }
    assert {reason: response.status_code for reason, response in refused.items()} == dict.fromkeys(
        refused, 409
    )

    # A row comes back only with its database.
    assert (await world.editor.client.delete(f"/pages/{row['id']}")).status_code == 204
    assert (await world.editor.client.delete(f"/pages/{database['id']}")).status_code == 204
    restored = await world.editor.client.post(f"/pages/{row['id']}/restore")
    assert restored.status_code == 409, restored.text
    assert (await world.editor.client.post(f"/pages/{database['id']}/restore")).status_code == 200
    assert (await world.editor.client.post(f"/pages/{row['id']}/restore")).status_code == 200
    assert (await world.editor.client.get(f"/database-rows/{row['id']}")).status_code == 200
