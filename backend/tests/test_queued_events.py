"""Events that came after the per-frame check of recipients are held to it: a frame still
waiting for a slow client when its reader loses access is checked again and dropped, and an
event sent by a job without a principal is addressed to current readers only."""

import json
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.auth.principal import Principal
from syna.messaging import tasks
from syna.realtime.hub import Connection, _write

from .conftest import Actor, Api, Streams, World
from .messaging import add_member, create_channel, join, post
from .test_comments import note, open_thread, page
from .test_messaging_realtime import _Recorder, _waiting, received


async def sent_after(
    db: AsyncSession,
    removed: Actor,
    kept: Actor,
    happen: Callable[[], Awaitable[None]],
    revoke: Callable[[], Awaitable[None]],
    waited: str,
) -> tuple[list[str], list[str]]:
    """The types two clients that read nothing are sent, of what ``happen`` publishes, once
    ``revoke`` took the access of the first while the frames waited in their queues."""
    connections = [Connection(Principal(user_id=actor.id), "hash") for actor in (removed, kept)]
    for connection in connections:
        await realtime.hub.attach(connection)
    try:
        await happen()
        for connection in connections:
            await _waiting(connection, waited)
        await revoke()
        await realtime.publish(db, "test.end", {}, realtime.to_users([removed.id, kept.id]))
        await db.commit()
        sent = []
        for connection in connections:
            await _waiting(connection, "test.end")
            connection.queue.put_nowait(None)
            recorder = _Recorder()
            await _write(recorder, connection)
            types = [json.loads(text)["type"] for text in recorder.sent]
            assert "test.end" in types
            sent.append(types)
        return sent[0], sent[1]
    finally:
        for connection in connections:
            await realtime.hub.detach(connection)


async def test_a_comment_event_waiting_for_a_slow_client_is_not_sent_after_a_removal(
    world: World, db: AsyncSession
) -> None:
    # Secret is private: the editor reads it only as a member, the admin as an admin.
    members = f"/projects/{world.secret}/members"
    added = await world.owner.client.post(members, json={"user_id": str(world.editor.id)})
    assert added.status_code == 201, added.text
    target = await page(world.owner, world.secret, level_rank=10)

    async def happen() -> None:
        await open_thread(world.owner, target["id"])

    async def revoke() -> None:
        gone = await world.owner.client.delete(f"{members}/{world.editor.id}")
        assert gone.status_code == 204, gone.text

    removed, kept = await sent_after(
        db, world.editor, world.admin, happen, revoke, "comment_thread.created"
    )
    assert [type for type in removed if type.startswith("comment")] == []
    assert "comment_thread.created" in kept


@pytest.mark.parametrize(
    "change", ["page raised", "page moved", "page trashed", "item raised", "item trashed"]
)
async def test_a_comment_event_waiting_for_a_slow_client_is_not_sent_once_its_target_changed(
    world: World, db: AsyncSession, change: str
) -> None:
    """A change of the level, the project or the trash of what was commented checks the frames
    already waiting again, as a change of a conversation does."""
    if change.startswith("page"):
        target, kind = await page(world.owner, world.general, level_rank=0), "page"
    else:
        target, kind = await note(world.owner, world.general, "Plan"), "memory_item"

    async def happen() -> None:
        await open_thread(world.owner, target["id"], target_type=kind)

    async def revoke() -> None:
        client = world.owner.client
        if change == "page raised":
            done = await client.put(f"/pages/{target['id']}/level", json={"level_rank": 10})
        elif change == "page moved":
            # To the private project, which the admin reads as an admin.
            done = await client.post(
                f"/pages/{target['id']}/move", json={"project_id": world.secret, "parent_id": None}
            )
        elif change == "page trashed":
            done = await client.delete(f"/pages/{target['id']}")
        elif change == "item raised":
            done = await client.put(f"/memory/items/{target['id']}/level", json={"level_rank": 10})
        else:
            done = await client.delete(f"/memory/items/{target['id']}")
        assert done.is_success, done.text

    # The viewer (clearance 0) read the target, the admin (20) still does unless it is trashed.
    removed, kept = await sent_after(
        db, world.viewer, world.admin, happen, revoke, "comment_thread.created"
    )
    assert [type for type in removed if type.startswith("comment")] == []
    assert ("comment_thread.created" in kept) == (not change.endswith("trashed"))


async def test_unread_counts_waiting_for_a_slow_client_are_not_sent_after_a_removal(
    api: Api, world: World, db: AsyncSession
) -> None:
    peer = await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    for actor in (peer, world.admin):
        assert (await add_member(world.editor, private, actor)).status_code == 200

    async def happen() -> None:
        await post(world.editor, private, "news")
        await tasks.publish_unread.func(conversation_id=private["id"])

    async def revoke() -> None:
        gone = await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
        assert gone.status_code == 204, gone.text

    removed, kept = await sent_after(db, peer, world.admin, happen, revoke, "read.updated")
    assert not {"read.updated", "message.created"} & set(removed)
    assert "read.updated" in kept


async def test_unread_counts_are_addressed_to_who_reads_the_conversation_now(
    api: Api, world: World, streams: Streams, db: AsyncSession
) -> None:
    peer = await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)
    channel = await create_channel(world.editor, world.general, "launch", level_rank=10)
    await join(peer, channel)
    connected = {"peer": await streams.connect(peer)}
    await post(world.editor, channel, "news")
    # Still a member by its row, no longer a reader: the job has no caller to check.
    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{peer.id}", json={"clearance_rank": 0}
    )
    assert lowered.status_code == 200, lowered.text
    await tasks.publish_unread.func(conversation_id=channel["id"])
    frames = await received(db, connected)
    assert [frame for frame in frames["peer"] if frame["type"] == "read.updated"] == []
