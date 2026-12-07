"""Notification reads, counts and writes stay inside the person's token scope."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging.models import Message

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, open_direct, post
from .search_support import note
from .test_mcp import token
from .test_mcp_databases import mcp_writes
from .test_notifications import centre, comment_mention, mention, open_thread, page, text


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


async def test_hidden_automation_input_is_filtered_before_count_page_and_update(
    api: Api, world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "Dispatch", level_rank=0)
    for line in ("First", "Second", "Restricted"):
        message = await post(world.admin, channel, f"{mention(world.editor)} {line}")
    source = await note(db, world.admin, world.general, "Plan", "Internal", level_rank=10)
    await db.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(integration={"input_ids": [str(source.id)]})
    )
    await db.commit()
    [hidden, *_] = (await centre(world.editor, unread=True))["items"]
    rest, credential = await api.token(world.editor, include_conversations=True, max_level_rank=0)
    page = (await rest.get("/notifications", params={"limit": 1})).json()
    assert page["unread_count"] == 2
    assert "Second" in page["items"][0]["excerpt"]
    assert (await rest.post("/notifications/read", json={"target_id": message["id"]})).json() == {
        "updated": 0
    }
    async with connect(credential["token"]) as client:
        listing = await ok(client, "list_notifications", limit=1)
        assert listing.data["counts"]["total"] == listing.data["unread_count"] == 2
        assert listing.data["has_more"]
        assert "Second" in listing.text
        assert (
            "First"
            in (await ok(client, "list_notifications", before=listing.data["items"][0]["id"])).text
        )
        assert (await ok(client, "mark_notifications_read", ids=[hidden["id"]])).data[
            "updated"
        ] == 0
        assert (await ok(client, "mark_notifications_read", all=True)).data["updated"] == 2
    assert [n["id"] for n in (await centre(world.editor, unread=True))["items"]] == [hidden["id"]]


async def test_notification_excerpts_show_their_source_levels(api: Api, world: World) -> None:
    for rank in (0, 10):
        channel = await create_channel(
            world.admin, world.general, f"channel-{rank}", level_rank=rank
        )
        await post(world.admin, channel, f"{mention(world.editor)} report {rank}")
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        listing = await ok(client, "list_notifications")
        for rank in (0, 10):
            assert f"#channel-{rank}, unread, level {rank}]" in listing.text


async def test_derived_excerpt_is_labelled_with_the_level_of_its_inputs(
    api: Api, world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "Digest", level_rank=0)
    message = await post(world.admin, channel, f"{mention(world.editor)} summary")
    source = await note(db, world.admin, world.general, "Plan", "Internal", level_rank=10)
    await db.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(integration={"input_ids": [str(source.id)]})
    )
    await db.commit()
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        listing = await ok(client, "list_notifications")
        assert "#Digest, unread, level 10]" in listing.text
        assert "level 0]" not in listing.text
