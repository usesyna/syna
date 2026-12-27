"""A message sent again with the same attempt, as when its answer was lost, is posted once."""

import asyncio
import uuid

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from syna.db import engine

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, history, join, open_direct, post
from .migration_support import run_migration


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def test_a_message_sent_again_is_there_once(world: World, peer: Actor) -> None:
    channel = await create_channel(world.owner, world.general)
    await join(peer, channel)
    attempt = str(uuid.uuid4())
    first = await post(world.owner, channel, "Once", attempt_id=attempt)
    assert (await post(world.owner, channel, "Once", attempt_id=attempt))["id"] == first["id"]
    # Another person, or another attempt, is another message.
    theirs = await post(peer, channel, "Mine", attempt_id=attempt)
    other = await post(world.owner, channel, "Once", attempt_id=str(uuid.uuid4()))
    ids = [item["id"] for item in (await history(world.owner, channel))["items"]]
    assert ids == [first["id"], theirs["id"], other["id"]]


async def test_a_message_sent_twice_at_once_is_there_once(world: World) -> None:
    channel = await create_channel(world.owner, world.general)
    attempt = str(uuid.uuid4())
    answers = await asyncio.gather(
        *(post(world.owner, channel, "Once", attempt_id=attempt) for _ in range(5))
    )
    assert len({answer["id"] for answer in answers}) == 1
    assert len((await history(world.owner, channel))["items"]) == 1


async def test_a_message_deleted_since_does_not_come_back(world: World) -> None:
    channel = await create_channel(world.owner, world.general)
    attempt = str(uuid.uuid4())
    first = await post(world.owner, channel, "Oops", attempt_id=attempt)
    assert (await world.owner.client.delete(f"/messages/{first['id']}")).status_code == 204
    again = await post(world.owner, channel, "Oops", attempt_id=attempt)
    assert (again["id"], again["body"]) == (first["id"], None)
    assert again["deleted_at"] is not None


async def test_an_attempt_says_nothing_of_a_channel_left(world: World, peer: Actor) -> None:
    private = await create_channel(world.owner, world.general, "board", is_private=True)
    assert (await add_member(world.owner, private, peer)).status_code in (200, 201)
    public = await create_channel(world.owner, world.general, "open")
    attempt = str(uuid.uuid4())
    await post(peer, private, "Between us", attempt_id=attempt)
    gone = await world.owner.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    assert gone.status_code == 204
    for channel, status in ((private, 404), (public, 409)):
        answer = await peer.client.post(
            f"/conversations/{channel['id']}/messages",
            json={"body": "Between us", "attempt_id": attempt},
        )
        assert answer.status_code == status, answer.text


async def test_an_attempt_is_not_used_for_another_message(world: World) -> None:
    channel = await create_channel(world.owner, world.general)
    other = await create_channel(world.owner, world.general, "other")
    attempt = str(uuid.uuid4())
    first = await post(world.owner, channel, "Once", attempt_id=attempt)
    # Edited since, it still answers to what posted it.
    await world.owner.client.patch(f"/messages/{first['id']}", json={"body": "Twice"})
    assert (await post(world.owner, channel, "Once", attempt_id=attempt))["id"] == first["id"]
    for where, sent in (
        (channel, {"body": "Twice"}),
        (channel, {"body": "Once", "thread_root_id": first["id"]}),
        (other, {"body": "Once"}),
    ):
        answer = await world.owner.client.post(
            f"/conversations/{where['id']}/messages", json={**sent, "attempt_id": attempt}
        )
        assert (answer.status_code, answer.json()["code"]) == (409, "message.attempt_reused")
    assert (await history(world.owner, other))["items"] == []


async def test_messages_of_all_workspaces_follow_the_same_rule(world: World, peer: Actor) -> None:
    direct = await open_direct(world.owner, world.acme, peer)
    path = f"/global-messages/conversations/{direct['id']}/messages"
    payload = {"body": "Once", "attempt_id": str(uuid.uuid4())}
    answers = [await world.owner.client.post(path, json=payload) for _ in range(2)]
    assert [answer.status_code for answer in answers] == [201, 201]
    assert answers[0].json()["id"] == answers[1].json()["id"]
    assert len((await history(world.owner, direct))["items"]) == 1
    changed = await world.owner.client.post(path, json={**payload, "body": "Another"})
    assert changed.json()["code"] == "message.attempt_reused"


async def test_the_index_of_the_attempts_does_not_wait_for_long(world: World) -> None:
    channel = await create_channel(world.owner, world.general)
    await post(world.owner, channel, "Once", attempt_id=str(uuid.uuid4()))
    await run_migration("f1b6c8d2a470", downgrade=True)
    try:
        # Somebody reads for a long time: an index made while others work waits for them.
        async with engine.connect() as reader:
            await reader.execution_options(isolation_level="REPEATABLE READ")
            await reader.execute(text("SELECT 1 FROM users"))
            async with asyncio.timeout(20):
                with pytest.raises(OperationalError) as stopped:
                    await run_migration("f1b6c8d2a470")
            assert isinstance(stopped.value.orig, LockNotAvailable)
    finally:
        # It starts again from where it stopped.
        await run_migration("f1b6c8d2a470")
    await post(world.owner, channel, "Twice", attempt_id=str(uuid.uuid4()))
