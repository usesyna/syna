"""Unread counts sent by the server when a message arrives, instead of counted by browsers."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging import tasks

from .conftest import Actor, Api, Streams, World
from .messaging import add_member, create_channel, join, mention, post
from .test_messaging_realtime import received, types


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def waiting(db: AsyncSession) -> int:
    """The jobs that will send unread counts."""
    return await db.scalar(
        text(
            "SELECT count(*) FROM procrastinate_jobs "
            "WHERE task_name = 'messaging.publish_unread' AND status = 'todo'"
        )
    )


def states(frames: list[dict]) -> list[dict]:
    return [frame["data"] for frame in frames if frame["type"] == "read.updated"]


async def test_a_new_message_sends_each_member_behind_it_their_own_counts(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    for actor in (peer, world.admin):
        await join(actor, channel)
    await peer.client.post(f"/conversations/{channel['id']}/read", json={})
    connected = {
        "editor": await streams.connect(world.editor),
        "peer": await streams.connect(peer),
        "admin": await streams.connect(world.admin),
        "viewer": await streams.connect(world.viewer),
        "laptop": await streams.connect(peer),
    }

    await post(world.editor, channel, "first")
    await post(world.editor, channel, f"{mention(world.admin)} second")
    # Both messages share one waiting job, which a worker runs a second later.
    assert await waiting(db) == 1
    await tasks.publish_unread.func(conversation_id=channel["id"])
    frames = await received(db, connected)

    # The author is not behind their own message; someone who cannot read it hears nothing.
    assert states(frames["editor"]) == []
    assert states(frames["viewer"]) == []
    assert types(frames["viewer"]) == []
    assert states(frames["admin"]) == [
        {
            "conversation_id": channel["id"],
            "last_read_seq": 1,
            "unread_count": 2,
            "mention_count": 1,
        }
    ]
    assert states(frames["peer"]) == states(frames["laptop"])
    [seen] = states(frames["peer"])
    assert (seen["unread_count"], seen["mention_count"], seen["last_read_seq"]) == (2, 0, 2)
    # One event per person and conversation, not one per message.
    assert [types(frames[name]).count("read.updated") for name in ("admin", "peer")] == [1, 1]


async def test_a_member_who_has_read_everything_or_lost_the_conversation_is_not_told(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    await add_member(world.editor, private, peer)
    await add_member(world.editor, private, world.admin)
    await post(world.editor, private, "before")
    await peer.client.post(f"/conversations/{private['id']}/read", json={})
    connected = {"peer": await streams.connect(peer), "admin": await streams.connect(world.admin)}

    await post(world.editor, private, "one more")
    removed = await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    assert removed.status_code == 204
    await tasks.publish_unread.func(conversation_id=private["id"])
    frames = await received(db, connected)

    assert states(frames["peer"]) == []
    assert [state["unread_count"] for state in states(frames["admin"])] == [2]


async def test_replies_that_mention_someone_change_their_mention_count_too(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    root = await post(world.editor, channel, "the plan")
    await peer.client.post(f"/conversations/{channel['id']}/read", json={})
    await tasks.publish_unread.func(conversation_id=channel["id"])
    reader = await streams.connect(peer)

    await post(world.editor, channel, f"{mention(peer)} look", thread_root_id=root["id"])
    await tasks.publish_unread.func(conversation_id=channel["id"])
    frames = await received(db, {"peer": reader})

    [state] = states(frames["peer"])
    assert (state["unread_count"], state["mention_count"]) == (0, 1)
