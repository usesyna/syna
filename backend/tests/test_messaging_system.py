"""System messages: what happens to a conversation, told in its history as data."""

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.memory.models import MemoryItem
from syna.messaging import tasks
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import Notification

from .automation_support import create_rule, run_due, runs_of
from .conftest import Actor, Api, Streams, World
from .messaging import (
    add_member,
    create_channel,
    history,
    join,
    my_conversations,
    open_direct,
    post,
)
from .test_messaging_realtime import received


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


def system(page: dict) -> list[dict]:
    """The system messages of a page of history, as their data."""
    return [message["system"] for message in page["items"] if message["author_kind"] == "system"]


def event(name: str, actor: Actor | None, user: Actor | None = None, **change) -> dict:
    return {
        "event": name,
        "actor_id": str(actor.id) if actor else None,
        "user_id": str(user.id) if user else None,
        "from": change.get("before"),
        "to": change.get("after"),
    }


@pytest.fixture
def created() -> Iterator[list[events.Event]]:
    seen: list[events.Event] = []

    async def handler(session: AsyncSession, found: events.Event) -> None:
        seen.append(found)

    events.subscribe(handler, actions=["message.create"])
    yield seen
    events.unsubscribe(handler)


async def test_joining_leaving_adding_and_removing_are_told_in_the_history(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch", is_private=True)
    await add_member(world.editor, channel, peer)
    await add_member(world.editor, channel, world.admin)
    left = await peer.client.post(f"/conversations/{channel['id']}/leave")
    assert left.status_code == 204
    removed = await world.editor.client.delete(
        f"/conversations/{channel['id']}/members/{world.admin.id}"
    )
    assert removed.status_code == 204
    public = await create_channel(world.editor, world.general, "news", level_rank=0)
    await join(world.viewer, public)
    await post(world.admin, public, "hello")

    assert system(await history(world.editor, channel, system=True)) == [
        event("member.added", world.editor, peer),
        event("member.added", world.editor, world.admin),
        event("member.left", peer, peer),
        event("member.removed", world.editor, world.admin),
    ]
    page = await history(world.editor, public, system=True)
    assert system(page) == [
        event("member.joined", world.viewer, world.viewer),
        event("member.joined", world.admin, world.admin),
    ]
    # The person posting in a public channel joins it, then writes: in that order.
    assert [message["author_kind"] for message in page["items"]] == ["system", "system", "person"]
    first = page["items"][0]
    assert (first["body"], first["author_id"], first["deleted_at"]) == ("", None, None)
    assert (first["thread_root_id"], first["reply_count"], first["mentions"]) == (None, 0, [])
    assert system({"items": [{"author_kind": "person", "system": None}]}) == []


async def test_a_rename_and_a_change_of_level_or_visibility_are_told_without_names(
    world: World,
) -> None:
    channel = await create_channel(world.editor, world.general, "layoffs", level_rank=10)
    first = await world.editor.client.patch(
        f"/conversations/{channel['id']}",
        json={"name": "team-a", "level_rank": 0, "confirm_widening": True},
    )
    assert first.status_code == 200, first.text
    second = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"is_private": True}
    )
    assert second.status_code == 200, second.text
    third = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"topic": "no system message for a topic"}
    )
    assert third.status_code == 200, third.text

    page = await history(world.editor, channel, system=True)
    assert system(page) == [
        event("conversation.renamed", world.editor),
        event("conversation.level_changed", world.editor, before=10, after=0),
        event("conversation.visibility_changed", world.editor, before="public", after="private"),
    ]
    # Not even the old name or the new one: names are not kept in a history.
    assert "layoffs" not in str(page)
    assert "team-a" not in str(page)


async def test_system_messages_are_never_mirrored_notified_or_counted(
    world: World, peer: Actor, created: list[events.Event], db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    await add_member(world.editor, channel, world.admin)
    await world.editor.client.patch(f"/conversations/{channel['id']}", json={"name": "team-a"})
    await peer.client.post(f"/conversations/{channel['id']}/leave")
    before = (await world.editor.client.get(f"/conversations/{channel['id']}")).json()

    await tasks.sync_memory.func(conversation_id=channel["id"])

    assert [found.action for found in created] == []
    # Being added to a channel notifies the person, as before; no message notifies anyone.
    about_messages = (
        select(func.count()).select_from(Notification).where(Notification.message_id.is_not(None))
    )
    assert await db.scalar(about_messages) == 0
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MemoryItem)
            .where(MemoryItem.connection_id == uuid.UUID(channel["id"]))
        )
        == 0
    )
    # Nobody has anything unread, and the conversation is not "active" because of them.
    mine = (await my_conversations(world.editor, world.acme))[channel["id"]]
    assert mine["membership"]["unread_count"] == 0
    assert (mine["last_seq"], mine["last_message_at"]) == (4, None)
    assert before["last_message_at"] is None
    search = await world.editor.client.get(
        f"/workspaces/{world.acme}/messages/search", params={"q": "renamed"}
    )
    assert search.status_code == 200
    assert search.json()["items"] == []


async def test_system_messages_reach_exactly_the_readers_on_the_stream(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    direct = await open_direct(world.editor, world.acme, peer)
    reader = await streams.connect(peer)
    outsider = await streams.connect(world.admin)
    await add_member(world.editor, private, peer)

    frames = await received(db, {"peer": reader, "admin": outsider})

    [told] = [f for f in frames["peer"] if f["type"] == "message.created"]
    assert told["data"]["message"]["system"] == event("member.added", world.editor, peer)
    assert "message.created" not in [frame["type"] for frame in frames["admin"]]
    assert direct["id"] not in str(frames)


async def test_a_token_without_the_conversations_option_reads_no_system_message(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    assert system(await history(world.editor, channel, system=True)) != []
    plain, _ = await api.token(world.editor)
    assert (await plain.get(f"/conversations/{channel['id']}/messages")).status_code == 404
    opted, _ = await api.token(world.editor, include_conversations=True)
    listed = await opted.get(f"/conversations/{channel['id']}/messages")
    assert system(listed.json()) != []


async def test_what_happens_to_a_conversation_asks_no_assistant_and_triggers_no_rule(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    log = await create_channel(world.admin, world.general, "log", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Echo",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"source_types": ["messaging"]},
        action={"type": "notify", "conversation_id": log["id"]},
    )
    channel = await create_channel(world.editor, world.general, "launch")
    await join(peer, channel)
    renamed = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"name": "syna"}
    )
    assert renamed.status_code == 200, renamed.text
    assert len(system(await history(world.editor, channel, system=True))) >= 2
    await run_due()
    await run_due()

    assert await runs_of(rule["id"]) == []
    assert await db.scalar(select(func.count()).select_from(AssistantRequest)) == 0
    mirrored = await db.scalar(
        select(func.count()).select_from(MemoryItem).where(MemoryItem.source_type == "messaging")
    )
    assert mirrored == 0
