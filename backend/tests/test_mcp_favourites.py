"""Only the current person's visible pins appear in their MCP sidebar list."""

from .conftest import Api, World
from .mcp_support import connect, ok
from .test_favourites import add
from .test_mcp import token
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
    async with connect(await token(api, world.admin)) as client:
        pins = await ok(client, "list_favourites", workspace_id=world.acme)
        assert "Confidential [page, level 20]" in pins.text
        assert "Plan [page, level 0]" in pins.text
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
