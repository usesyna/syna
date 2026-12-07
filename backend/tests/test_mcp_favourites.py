"""Only the current person's visible pins appear in their MCP sidebar list."""

import uuid

from syna.mcp import tools
from syna.mcp.invoke import invoke

from .conftest import Api, World
from .mcp_support import connect, ok
from .test_favourites import add
from .test_mcp import token
from .test_mcp_invoke import _session_of
from .test_whiteboards_nesting import page


async def test_list_favourites_keeps_order_and_filters_hidden_pins(api: Api, world: World) -> None:
    plan = await page(world.admin, world.general, "Plan", level_rank=0)
    hidden = await page(world.admin, world.general, "Confidential", level_rank=20)
    await add(world.admin, world.acme, "project", world.general)
    await add(world.admin, world.acme, "page", hidden["id"])
    await add(world.admin, world.acme, "page", plan["id"])
    await add(world.editor, world.acme, "project", world.general)
    async with connect(await token(api, world.admin, max_level_rank=0, read_only=True)) as client:
        pins = await ok(client, "list_favourites", workspace_id=world.acme)
        assert [p["target_id"] for p in pins.data["items"]] == [world.general, plan["id"]]
        assert hidden["id"] not in pins.dump()
    async with connect(await token(api, world.editor)) as client:
        pins = await ok(client, "list_favourites", workspace_id=world.acme)
        assert [p["target_id"] for p in pins.data["items"]] == [world.general]


async def test_favourite_writes_stay_with_a_browser_session(api: Api, world: World) -> None:
    await add(world.editor, world.acme, "project", world.general)
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "list_favourites" in names
        assert not names & {"add_favourite", "remove_favourite", "reorder_favourites"}
        pins = await ok(client, "list_favourites", workspace_id=world.acme)
        assert [p["target_id"] for p in pins.data["items"]] == [world.general]


async def test_favourite_handlers_apply_the_order_for_a_browser_principal(world: World) -> None:
    principal = await _session_of(world.editor)
    actor = tools.AssistantActor(uuid.uuid4(), uuid.uuid4())
    plan = await page(world.editor, world.general, "Plan")
    project = {"kind": "project", "target_id": world.general}
    document = {"kind": "page", "target_id": plan["id"]}

    async def write(tool: str, **args) -> dict:
        result = await invoke(principal, actor, tool, {"workspace_id": world.acme, **args})
        assert result.outcome is not None, result.code
        return result.outcome.data

    await write("add_favourite", **project)
    await write("add_favourite", **document)
    ordered = await write("reorder_favourites", items=[document, project])
    assert [row["target_id"] for row in ordered["items"]] == [plan["id"], world.general]
    await write("remove_favourite", **document)
    listed = await world.editor.client.get(f"/workspaces/{world.acme}/favourites")
    assert [row["target_id"] for row in listed.json()["items"]] == [world.general]
