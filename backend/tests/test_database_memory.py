"""Databases and rows in the memory: mirrored like every page, found by search at their level."""

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import engine
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.pages import tasks
from syna.pages.models import Page
from syna.search import indexing
from syna.search import service as search_service
from syna.search.models import EmbeddingState, MemoryChunk

from .conftest import BACKEND_DIR, Actor, World
from .database_support import add_property, create_database, create_row, update_row
from .search_support import install_embeddings, run_jobs, search, titles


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


async def test_a_raised_or_trashed_row_leaves_search_at_once(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hits, facets, index counts and passages lose the row without waiting for a job."""
    install_embeddings(monkeypatch)
    database = await create_database(world.editor, world.general, "Suppliers")
    notes = await add_property(world.editor, database, "Notes", "text")
    row = await create_row(world.editor, database, "Acme Farms")
    await update_row(world.editor, row, {notes["id"]: "organic watercress"})
    await sync_marked(db)
    await run_jobs()

    async def indexed(actor: Actor) -> int:
        response = await actor.client.get(f"/workspaces/{world.acme}/search/status")
        assert response.status_code == 200, response.text
        status = response.json()
        return sum(status[state.value] for state in EmbeddingState)

    async def passages(actor: Actor) -> list[str | None]:
        found = await search_service.retrieve(db, actor.principal, "watercress", k=20)
        await db.rollback()
        return [passage.title for passage in found]

    def facet_counts(page: dict) -> dict[str, int]:
        return {facet["value"]: facet["count"] for facet in page["facets"]["kinds"]}

    for actor in (world.editor, world.admin, world.owner):
        found = await search(actor.client, "watercress")
        assert (found["mode"], titles(found)) == ("hybrid", ["Acme Farms"])
        assert facet_counts(found) == {"page": 1}
        assert await passages(actor) == ["Acme Farms"]
    admin_before = await indexed(world.admin)

    # Above the editor and the admin, at once: no sync, no job in between.
    raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    for actor in (world.editor, world.admin):
        found = await search(actor.client, "watercress")
        assert (titles(found), facet_counts(found), found["next_cursor"]) == ([], {}, None)
        assert await passages(actor) == []
    assert await indexed(world.admin) == admin_before - 1
    assert titles(await search(world.owner.client, "watercress")) == ["Acme Farms"]
    owner_before = await indexed(world.owner)

    trashed = await world.owner.client.delete(f"/database-rows/{row['id']}")
    assert trashed.status_code == 204, trashed.text
    found = await search(world.owner.client, "watercress")
    assert (titles(found), facet_counts(found)) == ([], {})
    assert await passages(world.owner) == []
    assert await indexed(world.owner) == owner_before - 1
    # The database itself is still found.
    assert titles(await search(world.owner.client, "suppliers")) == ["Suppliers"]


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


def _run_migration(connection: Connection, name: str) -> None:
    path = next(Path(BACKEND_DIR, "migrations", "versions").glob(f"*_{name}.py"))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()


async def test_a_row_mirror_awaiting_its_rebuild_is_neither_readable_nor_searchable(
    db: AsyncSession, world: World
) -> None:
    owner, viewer = world.owner, world.viewer.client
    deals = await create_database(owner, world.general, "Deals", level_rank=0)
    notes = await add_property(owner, deals, "Notes", "text")
    deal = await create_row(owner, deals, "Quarterly review", values={notes["id"]: "watercress"})
    plain = await create_row(owner, deals, "Annual review", values={notes["id"]: "lemonade"})
    await sync_marked(db)
    # Written while mirrors still carried the content of related rows, since raised.
    await memory.mirror_page(
        db,
        page_id=uuid.UUID(deal["id"]),
        project_id=uuid.UUID(world.general),
        level_rank=0,
        title="Quarterly review",
        body="Quarterly review\nNotes: watercress\nCompany: Globex\nCodenames: bluefalcon",
    )
    await db.commit()
    assert titles(await search(viewer, "bluefalcon")) == ["Quarterly review"]

    async with engine.begin() as connection:
        await connection.run_sync(_run_migration, "rebuild_row_mirrors")
        await connection.run_sync(_run_migration, "blank_row_mirrors_awaiting_rebuild")

    # Before any job runs: no old text in the mirrors, their chunks or search.
    for word in ("bluefalcon", "watercress", "lemonade"):
        assert titles(await search(viewer, word)) == []
    mirrors = await db.execute(
        select(MemoryItem.body, MemoryItem.summary).where(
            MemoryItem.external_id.in_([deal["id"], plain["id"]])
        )
    )
    assert [tuple(mirror) for mirror in mirrors] == [("", None), ("", None)]
    chunks = await db.scalar(
        select(func.count())
        .select_from(MemoryChunk)
        .join(MemoryItem, MemoryItem.id == MemoryChunk.item_id)
        .where(MemoryItem.external_id.in_([deal["id"], plain["id"]]))
    )
    assert chunks == 0
    await db.rollback()

    # The rebuild writes them again, also a mirror whose text is the same as before.
    await sync_marked(db)
    assert titles(await search(viewer, "bluefalcon")) == []
    assert titles(await search(viewer, "watercress")) == ["Quarterly review"]
    assert titles(await search(viewer, "lemonade")) == ["Annual review"]


async def test_a_mirror_whose_indexing_fails_keeps_no_old_chunks(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    notes = await add_property(world.owner, deals, "Notes", "text")
    deal = await create_row(world.owner, deals, "Review", values={notes["id"]: "watercress"})
    await sync_marked(db)
    assert titles(await search(world.viewer.client, "watercress")) == ["Review"]

    async def broken(session: AsyncSession, item_id: uuid.UUID) -> None:
        raise RuntimeError("index unavailable")

    original = indexing.index_item
    monkeypatch.setattr(indexing, "index_item", broken)
    await update_row(world.owner, deal, {notes["id"]: "parsley"})
    await sync_marked(db)
    # The new text is not indexed yet; the old one is not found beside it either.
    assert titles(await search(world.viewer.client, "watercress")) == []

    monkeypatch.setattr(indexing, "index_item", original)
    await indexing.index_stale(db, workspace_id=None, limit=100)
    await db.commit()
    assert titles(await search(world.viewer.client, "parsley")) == ["Review"]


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
