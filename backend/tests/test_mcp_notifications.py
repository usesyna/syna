"""Notification reads, counts and writes stay inside the person's token scope."""

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import open_direct, post
from .test_mcp import token
from .test_mcp_databases import mcp_writes
from .test_notifications import centre, comment_mention, open_thread, page, text


async def test_mark_ids_and_all_only_touch_visible_personal_notifications(
    api: Api, world: World
) -> None:
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, direct, "Private message")
    plan = await page(world.editor, world.general)
    for line in ("First", "Second"):
        await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(line)])
    [foreign, *_] = (await centre(world.editor))["items"]
    async with connect(await token(api, world.viewer)) as client:
        listing = await ok(client, "list_notifications", unread=True, limit=1)
        assert listing.data["counts"]["total"] == listing.data["unread_count"] == 2
        assert "Private message" not in listing.dump()
        first = listing.data["items"][0]["id"]
        assert (await ok(client, "list_notifications", before=first)).data["items"][0][
            "id"
        ] != first
        assert (await ok(client, "mark_notifications_read", ids=[first, foreign["id"]])).data[
            "updated"
        ] == 1
        assert (await call(client, "mark_notifications_read")).is_error
        assert (await ok(client, "mark_notifications_read", all=True)).data["updated"] == 1
        assert (await ok(client, "list_notifications", unread=True)).data["counts"]["total"] == 0
    assert (await centre(world.viewer, unread=True))["items"][0]["kind"] == "direct_message"
    assert (await centre(world.editor, unread=True))["unread_count"] == 2
    assert len(await mcp_writes(api, world, "mark_notifications_read")) == 2
