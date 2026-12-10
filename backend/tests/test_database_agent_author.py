"""A row an agent wrote for a person says so, next to the person, where it names its author."""

import pytest
from mcp.types import Implementation
from sqlalchemy import text

from syna.db import SessionLocal
from syna.mcp.server import rate_limit

from .conftest import Api, World
from .database_support import create_database, create_row, get_row, run_query, update_row
from .mcp_support import connect, ok
from .migration_support import run_migration
from .test_pages import create as create_page


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def test_a_row_created_through_a_token_names_the_agent_and_the_person(
    api: Api, world: World
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    by_hand = await create_row(world.editor, database, "By hand")
    _, created = await api.token(world.editor, name="Sales agent")
    async with connect(created["token"]) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "By an agent"}]
        )
    row_id = added.data["rows"][0]["id"]

    row = await get_row(world.editor, {"id": row_id})
    assert row["created_by_id"] == str(world.editor.id)
    assert row["created_by_agent"]["agent"] == "mcp"
    assert row["created_by_agent"]["client_name"]
    assert row["updated_by_agent"] == row["created_by_agent"]
    hand = await get_row(world.editor, by_hand)
    assert hand["created_by_agent"] is None
    assert hand["updated_by_agent"] is None

    listed = {item["id"]: item for item in (await run_query(world.editor, database))["rows"]}
    assert listed[row_id]["created_by_agent"] == row["created_by_agent"]
    assert listed[by_hand["id"]]["created_by_agent"] is None

    # The person edits it by hand: the creation stays the agent's, the last edit is theirs.
    edited = await update_row(world.editor, {"id": row_id}, {}, title="Edited by hand")
    assert edited["updated_by_agent"] is None
    assert edited["created_by_agent"] == row["created_by_agent"]
    assert (await get_row(world.editor, {"id": row_id}))["created_by_agent"] is not None

    async with connect(created["token"]) as client:
        await ok(
            client,
            "update_row",
            row_id=row_id,
            base_version=edited["version"],
            title="Renamed by an agent",
        )
    again = await get_row(world.editor, {"id": row_id})
    assert again["updated_by_agent"]["agent"] == "mcp"
    assert again["updated_by_id"] == str(world.editor.id)


async def test_a_row_created_through_the_api_with_a_token_names_the_token(
    api: Api, world: World
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    credential, _ = await api.token(world.editor, name="Importer")
    response = await credential.post(f"/databases/{database['id']}/rows", json={"title": "Sync"})
    assert response.status_code == 201, response.text
    row = await get_row(world.editor, response.json())
    assert row["created_by_agent"] == {"agent": "mcp", "client_name": "Importer"}


async def test_rows_an_agent_created_before_it_was_recorded_are_named_from_the_audit(
    api: Api, world: World
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    by_hand = await create_row(world.editor, database, "By hand")
    _, created = await api.token(world.editor, name="Sales agent")
    async with connect(created["token"]) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "By an agent"}]
        )
    row_id = added.data["rows"][0]["id"]

    async with SessionLocal.begin() as session:
        await session.execute(text("UPDATE pages SET created_by_agent = NULL"))
    await run_migration("5c1f8a3d6e72")

    async with SessionLocal() as session:
        found = dict(
            (
                await session.execute(
                    text("SELECT id::text, created_by_agent FROM pages WHERE id::text = ANY(:ids)"),
                    {"ids": [row_id, by_hand["id"]]},
                )
            ).all()
        )
    assert found[by_hand["id"]] is None
    assert found[row_id]["agent"] == "mcp"
    assert found[row_id]["token_id"] == created["id"]
    assert found[row_id]["user_id"] == str(world.editor.id)
    assert found[row_id]["client_name"]
    assert isinstance(found[row_id]["level_rank"], int)


async def test_the_backfill_uses_the_level_of_the_creation_and_replaces_an_earlier_record(
    api: Api, world: World
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    _, created = await api.token(world.editor, name="Sales agent")
    async with connect(created["token"]) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "By an agent"}]
        )
    row_id = added.data["rows"][0]["id"]

    # Stamped by an earlier version at a level the row never had at its creation.
    async with SessionLocal.begin() as session:
        await session.execute(
            text(
                "UPDATE pages SET created_by_agent = jsonb_build_object('agent', 'mcp', "
                "'level_rank', 99) WHERE id::text = :id"
            ),
            {"id": row_id},
        )
    await run_migration("5c1f8a3d6e72")

    async with SessionLocal() as session:
        stamped, recorded = (
            await session.execute(
                text(
                    "SELECT p.created_by_agent ->> 'level_rank', "
                    "(SELECT e.metadata ->> 'level_rank' FROM audit_events e "
                    "WHERE e.action = 'page.create' AND e.target_id = p.id::text) "
                    "FROM pages p WHERE p.id::text = :id"
                ),
                {"id": row_id},
            )
        ).one()
    assert stamped == recorded


async def test_the_agent_is_not_named_once_the_row_was_made_less_confidential(
    api: Api, world: World
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    _, created = await api.token(world.editor, name="Sales agent")
    async with connect(created["token"]) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "By an agent"}]
        )
    row_id = added.data["rows"][0]["id"]
    assert (await get_row(world.editor, {"id": row_id}))["created_by_agent"] is not None

    # It was written at a level above the one the row has now.
    async with SessionLocal.begin() as session:
        await session.execute(
            text(
                "UPDATE pages SET created_by_agent = jsonb_set(created_by_agent, '{level_rank}', "
                "to_jsonb(level_rank + 1)), updated_by_agent = jsonb_set(updated_by_agent, "
                "'{level_rank}', to_jsonb(level_rank + 1)) WHERE id::text = :id"
            ),
            {"id": row_id},
        )
    row = await get_row(world.editor, {"id": row_id})
    assert row["created_by_id"] == str(world.editor.id)
    assert (row["created_by_agent"], row["updated_by_agent"]) == (None, None)
    listed = {item["id"]: item for item in (await run_query(world.editor, database))["rows"]}
    assert listed[row_id]["created_by_agent"] is None


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_the_agent_is_named_by_its_client_or_else_by_its_token(
    api: Api, world: World, mode: str
) -> None:
    database = await create_database(world.editor, world.general, "Leads")
    _, created = await api.token(world.editor, name="Sales agent")
    async with connect(
        created["token"], mode=mode, client_info=Implementation(name="Cursor", version="3.1")
    ) as client:
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "By an agent"}]
        )
    row = await get_row(world.editor, {"id": added.data["rows"][0]["id"]})
    # A client of the older protocol says who it is when it connects, and the server keeps no
    # session to remember it by: that agent shows under the name of its token.
    expected = "Cursor" if mode == "auto" else "Sales agent"
    assert row["created_by_agent"] == {"agent": "mcp", "client_name": expected}


async def test_a_file_an_agent_uploads_never_shows_the_name_of_its_token(
    api: Api, world: World
) -> None:
    page = await create_page(world.editor, world.general, "Notes")
    _, created = await api.token(world.editor, name="Laptop  secret label")
    # The older protocol keeps no session: the client gave no name when the file arrives.
    async with connect(created["token"], mode="legacy") as client:
        await ok(
            client,
            "upload_file",
            page_id=page["id"],
            content_base64="UHVtcCBtYWludGVuYW5jZS4=",
            filename="notes.txt",
        )
    response = await world.editor.client.get(f"/projects/{world.general}/files")
    assert response.status_code == 200, response.text
    [entry] = response.json()["files"]
    assert entry["uploader"]["kind"] == "agent"
    assert "secret label" not in response.text
