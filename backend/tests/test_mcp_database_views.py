"""Views and dates through MCP: those of a page, those deleted, times without an offset."""

import uuid

import pytest
from sqlalchemy import select, update

from syna.mcp.server import rate_limit
from syna.workspaces.models import Workspace

from .conftest import Api, World
from .database_support import add_property, create_database, create_row
from .mcp_support import call, connect, ok
from .test_whiteboards_embedding import page


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def test_an_agent_makes_and_changes_the_view_of_a_page(api: Api, world: World) -> None:
    host = await page(world.editor, world.general, "Host", level_rank=0)
    tasks = await create_database(world.owner, world.general, "Tasks", level_rank=0)
    await create_row(world.owner, tasks, "Ship", level_rank=0)
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        made = await ok(
            client,
            "create_view",
            database_id=tasks["id"],
            name="Here",
            page_id=host["id"],
            source_view_id=tasks["views"][0]["id"],
            config={"row_limit": 10, "filter": {"property": "Name", "operator": "is_not_empty"}},
        )
        view = made.data["view"]
        assert view["page_id"] == host["id"]
        assert view["config"]["row_limit"] == 10
        assert view["id"] not in [item["id"] for item in made.data["views"]]
        await ok(
            client,
            "update_page",
            id=host["id"],
            mode="append",
            markdown=f"[Here]({made.data['embed']})",
        )
        target = {"database_id": tasks["id"], "view_id": view["id"]}
        changed = await ok(client, "update_view", **target, name="Mine", layout="list")
        assert changed.data["view"]["layout"] == "list"
        refused = await call(
            client, "update_view", **target, move_before_view_id=tasks["views"][0]["id"]
        )
        assert refused.error["code"] == "request.invalid"
        read = await ok(client, "get_page", id=host["id"])
        assert f"[Mine]({made.data['embed']})" in read.data["markdown"]
    _, token = await api.token(world.viewer)
    async with connect(token["token"]) as client:
        assert (await call(client, "update_view", **target, name="No")).is_error


async def test_a_deleted_view_is_listed_and_comes_back(api: Api, world: World) -> None:
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        made = await ok(
            client, "create_view", database_id=tasks["id"], name="Old", config={"row_limit": 10}
        )
        target = {"database_id": tasks["id"], "view_id": made.data["view"]["id"]}
        await ok(client, "delete_view", **target)
        listed = await ok(client, "get_database", id=tasks["id"])
        assert [view["id"] for view in listed.data["deleted_views"]] == [target["view_id"]]
        back = await ok(client, "restore_view", **target)
        assert back.data["view"]["config"]["row_limit"] == 10
        assert (await call(client, "restore_view", **target)).is_error
        listed = await ok(client, "get_database", id=tasks["id"])
        assert listed.data["deleted_views"] == []


async def test_a_time_without_an_offset_is_in_the_zone_of_the_workspace(
    api: Api, world: World, db
) -> None:
    acme = Workspace.id == uuid.UUID(world.acme)
    settings = await db.scalar(select(Workspace.settings).where(acme))
    zoned = {**(settings or {}), "time_zone": "Europe/Rome"}
    await db.execute(update(Workspace).where(acme).values(settings=zoned))
    await db.commit()
    tasks = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    due = (await add_property(world.editor, tasks, "Due", "date"))["id"]
    given = {
        "2026-01-15T10:00": "2026-01-15T09:00:00Z",
        "2026-07-15 10:00:00": "2026-07-15T08:00:00Z",
        "2026-07-15T10:00:00Z": "2026-07-15T10:00:00Z",
        "2026-07-15T10:00:00+05:00": "2026-07-15T05:00:00Z",
        "2026-07-15": "2026-07-15",
    }
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        rows = await ok(
            client,
            "create_rows",
            database_id=tasks["id"],
            rows=[{"title": text, "values": {"Due": text}} for text in given],
        )
        for row, expected in zip(rows.data["rows"], given.values(), strict=True):
            read = (await world.editor.client.get(f"/database-rows/{row['id']}")).json()
            assert read["values"][due]["start"] == expected


async def test_an_agent_lays_out_a_dashboard_whose_numbers_follow_the_reader(
    api: Api, world: World
) -> None:
    host = await page(world.owner, world.general, "Numbers", level_rank=0)
    deals = await create_database(world.owner, world.general, "Deals", level_rank=0)
    await create_row(world.owner, deals, "Open deal", level_rank=0)
    await create_row(world.owner, deals, "Kept quiet", level_rank=30)
    _, token = await api.token(world.owner)
    async with connect(token["token"]) as client:
        made = await ok(
            client,
            "create_view",
            database_id=deals["id"],
            name="How many",
            layout="chart",
            page_id=host["id"],
            config={"chart": {"type": "number", "aggregation": "count"}},
        )
        written = (
            ":::database-filter dates=this_month person=me\n:::\n\n"
            f"::::columns\n:::column\n[How many]({made.data['embed']})\n:::\n"
            ":::column\nSecond\n:::\n::::\n"
        )
        await ok(client, "update_page", id=host["id"], markdown=written, base_version=0)
        read = (await ok(client, "get_page", id=host["id"])).data["markdown"]
    assert ":::database-filter dates=this_month person=me\n:::" in read
    assert f":::column\n[How many]({made.data['embed']})\n:::" in read
    # What the page adds to the question of the view narrows it, under the access of the reader.
    created = next((p for p in deals["properties"] if p["type"] == "created_time"), None)
    created = created or await add_property(world.owner, deals, "Added", "created_time")
    asked = {
        "view_id": made.data["view"]["id"],
        "filter": {
            "and": [{"property": created["id"], "operator": "is_within", "value": "this_month"}]
        },
        "chart_only": True,
    }
    counts = []
    for who in (world.owner, world.viewer):
        answer = await who.client.post(f"/databases/{deals['id']}/query", json=asked)
        assert answer.status_code == 200, answer.text
        counts.append(answer.json()["total"])
    assert counts == [2, 1]
