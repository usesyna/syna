"""Databases and rows in the memory: mirrored like every page, found by search at their level."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages import tasks
from syna.pages.models import Page
from syna.search import service as search_service
from syna.search.models import EmbeddingState

from .conftest import Actor, World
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
