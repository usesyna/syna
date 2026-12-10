"""A row an agent wrote for a person says so, next to the person, where it names its author."""

import pytest

from syna.mcp.server import rate_limit

from .conftest import Api, World
from .database_support import create_database, create_row, get_row, run_query, update_row
from .mcp_support import connect, ok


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
