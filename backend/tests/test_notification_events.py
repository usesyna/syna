"""The events of the notification centre and of read state reach a person only while they
can read what the event is about, and wait behind a workspace's two-step requirement."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime

from .conftest import Actor, Streams, World
from .messaging import add_member, create_channel, mention, post
from .test_notifications import comment_mention, open_thread, page, text
from .test_two_step import enrol

PERSONAL = {"notification.created", "notification.read", "read.updated", "preferences.updated"}


async def cursor_of(streams: Streams, actor: Actor, db: AsyncSession) -> int:
    """A cursor of the person's stream as it is now, as a client that goes offline keeps."""
    stream = await streams.connect(actor)
    await realtime.publish(db, "test.mark", {}, realtime.to_users([actor.id]))
    await db.commit()
    seq = (await stream.expect("test.mark"))["seq"]
    await stream.close()
    return seq


async def replayed(streams: Streams, actor: Actor, cursor: int, db: AsyncSession) -> list[dict]:
    resumed = await streams.connect(actor, cursor=cursor)
    assert resumed.hello["data"]["resumed"] is True
    await realtime.publish(db, "test.end", {}, realtime.to_users([actor.id]))
    await db.commit()
    return [frame for frame in await resumed.until("test.end") if frame["type"] in PERSONAL]


async def test_nothing_personal_about_a_channel_is_replayed_after_leaving_it(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(
        world.editor, world.general, "board", is_private=True, level_rank=0
    )
    assert (await add_member(world.editor, channel, world.viewer)).status_code == 200
    cursor = await cursor_of(streams, world.viewer, db)
    # Offline: mentioned, then reading, muting and clearing on another device.
    await post(world.editor, channel, f"{mention(world.viewer)} the numbers")
    url = f"/conversations/{channel['id']}"
    assert (await world.viewer.client.patch(f"{url}/preferences", json={"muted": True})).is_success
    assert (await world.viewer.client.post(f"{url}/read", json={})).is_success
    cleared = await world.viewer.client.post(
        "/notifications/read", json={"conversation_id": channel["id"]}
    )
    assert cleared.is_success
    removed = await world.editor.client.delete(f"{url}/members/{world.viewer.id}")
    assert removed.status_code == 204, removed.text

    frames = await replayed(streams, world.viewer, cursor, db)
    assert frames == [], [frame["type"] for frame in frames]


async def test_nothing_personal_is_replayed_after_a_workspace_removal(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    plan = await page(world.editor, world.general, "Plan")
    cursor = await cursor_of(streams, world.viewer, db)
    await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(" look")])
    assert (await world.viewer.client.post("/notifications/read", json={})).is_success
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.status_code == 204, removed.text

    frames = await replayed(streams, world.viewer, cursor, db)
    assert frames == [], [frame["type"] for frame in frames]


async def test_personal_events_wait_behind_the_two_step_requirement(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    assert (await add_member(world.editor, channel, world.viewer)).status_code == 200
    cursor = await cursor_of(streams, world.viewer, db)
    await post(world.editor, channel, f"{mention(world.viewer)} ready?")
    url = f"/conversations/{channel['id']}"
    assert (await world.viewer.client.patch(f"{url}/preferences", json={"muted": True})).is_success
    assert (await world.viewer.client.post(f"{url}/read", json={})).is_success
    assert (await world.viewer.client.post("/notifications/read", json={})).is_success
    await enrol(world.owner)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text

    frames = await replayed(streams, world.viewer, cursor, db)
    assert frames == [], [frame["type"] for frame in frames]
    assert str(uuid.UUID(channel["id"])) not in str(frames)
