"""Messaging on the realtime stream: live delivery to the right people only, ordering,
resume and revocation."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.exceptions import ConnectionClosed

from syna import realtime
from syna.auth.principal import Principal
from syna.messaging import throttle
from syna.realtime.hub import (
    CLOSE_TRY_AGAIN,
    CLOSE_UNAUTHENTICATED,
    Connection,
    _write,
    seq_of,
)
from syna.realtime.models import RealtimeEvent

from .conftest import FRAME_TIMEOUT, PASSWORD, Actor, Api, Stream, Streams, World
from .messaging import add_member, create_channel, join, mention, open_direct, post
from .test_guests import invite_guest
from .test_two_step import enrol

SKIPPED = {"presence.changed", "test.end"}


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def connect(streams: Streams, *actors: Actor) -> dict[str, Stream]:
    """A stream per actor, named after the local part of their email."""
    return {actor.email.split("@")[0]: await streams.connect(actor) for actor in actors}


async def received(db: AsyncSession, connected: dict[str, Stream]) -> dict[str, list[dict]]:
    """What each stream received so far, in order, presence aside.

    A closing event is sent to everyone first: nothing is waited for by guessing a delay.
    """
    people = {stream.hello["data"]["user_id"] for stream in connected.values()}
    await realtime.publish(db, "test.end", {}, realtime.to_users(uuid.UUID(id) for id in people))
    await db.commit()
    return {
        name: [frame for frame in await stream.until("test.end") if frame["type"] not in SKIPPED]
        for name, stream in connected.items()
    }


def types(frames: list[dict]) -> list[str]:
    return [frame["type"] for frame in frames]


def bodies(frames: list[dict]) -> list[str]:
    """The texts people wrote; what happened to a conversation is not among them."""
    return [
        frame["data"]["message"]["body"]
        for frame in frames
        if frame["type"] == "message.created"
        and frame["data"]["message"]["author_kind"] != "system"
    ]


# --- Who receives what ------------------------------------------------------


async def test_messages_reach_exactly_the_people_who_can_read_the_conversation(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    restricted = await create_channel(world.admin, world.general, "Board", level_rank=20)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    people = (world.owner, world.admin, world.editor, peer, world.viewer, world.outsider)
    connected = await connect(streams, *people)

    sent = await post(world.editor, public, "to the project")
    await post(world.admin, restricted, "to the cleared")
    await post(world.editor, private, "to the members")
    await post(peer, direct, "to you")

    frames = await received(db, connected)
    assert {name: bodies(got) for name, got in frames.items()} == {
        # The owner is the instance admin too: private conversations stay closed to them.
        "owner": ["to the project", "to the cleared"],
        "admin": ["to the project", "to the cleared"],
        "editor": ["to the project", "to the members", "to you"],
        "peer": ["to the project", "to the members", "to you"],
        "viewer": [],
        "outsider": [],
    }
    for name in ("owner", "admin", "viewer", "outsider"):
        assert private["id"] not in str(frames[name])
        assert direct["id"] not in str(frames[name])
    # The event carries the message as the API returns it.
    [event] = [f for f in frames["peer"] if f["data"].get("message", {}).get("id") == sent["id"]]
    assert event["data"]["message"] == sent
    assert (event["workspace_id"], seq_of(event["seq"]) > 0) == (world.acme, True)


async def test_the_messages_of_a_conversation_arrive_in_their_order(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    for actor in (peer, world.admin):
        await join(actor, channel)
    reader = await streams.connect(world.owner)

    async def burst(actor: Actor) -> None:
        for n in range(10):
            await post(actor, channel, f"{actor.email} {n}")

    await asyncio.gather(*(burst(actor) for actor in (world.editor, peer, world.admin)))

    frames = (await received(db, {"owner": reader}))["owner"]
    messages = [frame["data"]["message"] for frame in frames if frame["type"] == "message.created"]
    # After the two messages that say who joined.
    assert [message["seq"] for message in messages] == list(range(3, 33))
    assert [seq_of(frame["seq"]) for frame in frames] == sorted(
        seq_of(frame["seq"]) for frame in frames
    )
    history = await world.owner.client.get(f"/conversations/{channel['id']}/messages")
    assert [message["id"] for message in messages] == [
        item["id"] for item in history.json()["items"] if item["author_kind"] != "system"
    ]


async def test_threads_reactions_edits_and_deletions_are_announced(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    reader = await streams.connect(world.admin)

    root = await post(world.editor, channel, "the plan")
    reply = await post(peer, channel, "a reply", thread_root_id=root["id"])
    await peer.client.put(f"/messages/{root['id']}/reactions/🎉")
    await peer.client.put(f"/messages/{root['id']}/reactions/🎉")  # no change, no event
    await peer.client.delete(f"/messages/{root['id']}/reactions/🎉")
    await world.editor.client.patch(f"/messages/{root['id']}", json={"body": "the new plan"})
    await peer.client.put(f"/messages/{root['id']}/pin")
    await peer.client.delete(f"/messages/{reply['id']}")

    frames = (await received(db, {"admin": reader}))["admin"]
    assert types(frames) == [
        "message.created",
        "message.created",
        "thread.updated",
        "reaction.added",
        "reaction.removed",
        "message.updated",
        "message.updated",
        "message.deleted",
        "thread.updated",
    ]
    data = [frame["data"] for frame in frames]
    assert data[2] == {
        "conversation_id": channel["id"],
        "root_id": root["id"],
        "reply_count": 1,
        "reply_user_ids": [str(peer.id)],
        "last_reply_at": data[2]["last_reply_at"],
    }
    assert data[3] == {
        "conversation_id": channel["id"],
        "message_id": root["id"],
        "emoji": "🎉",
        "custom_emoji_id": None,
        "user_id": str(peer.id),
    }
    assert (data[5]["message"]["body"], data[5]["message"]["edited_at"] is not None) == (
        "the new plan",
        True,
    )
    assert data[6]["message"]["pinned_by_id"] == str(peer.id)
    assert data[7] == {
        "conversation_id": channel["id"],
        "message_id": reply["id"],
        "seq": reply["seq"],
        "thread_root_id": root["id"],
    }
    assert (data[8]["reply_count"], data[8]["reply_user_ids"]) == (0, [])


async def test_read_state_notifications_and_preferences_go_only_to_the_person(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    for actor in (peer, world.admin):
        await join(actor, channel)
    connected = await connect(streams, world.editor, world.admin, peer)
    connected |= {"laptop": await streams.connect(peer), "phone": await streams.connect(peer)}

    message = await post(world.editor, channel, f"{mention(peer)} ready?")
    await peer.client.post(f"/conversations/{channel['id']}/read", json={})
    await peer.client.patch(f"/conversations/{channel['id']}/preferences", json={"muted": True})

    frames = await received(db, connected)
    assert types(frames["laptop"]) == [
        "message.created",
        "notification.created",
        "read.updated",
        "preferences.updated",
    ]
    assert types(frames["laptop"]) == types(frames["phone"]) == types(frames["peer"])
    assert types(frames["editor"]) == types(frames["admin"]) == ["message.created"]
    notified, read, preferences = (frame["data"] for frame in frames["phone"][1:])
    assert notified == {
        "kind": "mention",
        "workspace_id": world.acme,
        "source": {"type": "conversation", "id": channel["id"]},
        "target": {"type": "message", "id": message["id"]},
        "thread_id": None,
        "conversation_id": channel["id"],
        "message_id": message["id"],
        "actor_id": str(world.editor.id),
    }
    assert read == {
        "conversation_id": channel["id"],
        "last_read_seq": 3,
        "unread_count": 0,
        "mention_count": 0,
    }
    assert preferences == {
        "conversation_id": channel["id"],
        "notify": "mentions",
        "muted": True,
        "welcome_pending": False,
        "muted_until": None,
    }


async def test_typing_reaches_the_readers_of_the_conversation(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    connected = await connect(streams, world.editor, peer, world.admin)

    await connected["peer"].send(type="typing", conversation_id=private["id"])
    await world.editor.client.post(f"/conversations/{private['id']}/typing", json={})
    # Someone who cannot read the conversation cannot type in it either.
    await connected["admin"].send(type="typing", conversation_id=private["id"])
    await connected["admin"].send(type="typing", conversation_id="not-an-id")
    refusals = [(await connected["admin"].expect("error"))["data"] for _ in range(2)]

    assert refusals == [
        {
            "request": "typing",
            "detail": "Conversation not found",
            "code": "conversation.not_found",
            "params": {},
        },
        {
            "request": "typing",
            "detail": "Invalid message",
            "code": "realtime.invalid_message",
            "params": {},
        },
    ]
    frames = await received(db, connected)
    for name in ("editor", "peer"):
        typing = [frame for frame in frames[name] if frame["type"] == "typing"]
        assert sorted(frame["data"]["user_id"] for frame in typing) == sorted(
            [str(peer.id), str(world.editor.id)]
        )
        assert typing[0]["data"]["conversation_id"] == private["id"]
        assert typing[0]["seq"] is None
    assert frames["admin"] == []


# --- Conversations and members ----------------------------------------------


async def test_posts_and_typing_are_limited_per_person(
    world: World, peer: Actor, streams: Streams, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throttle.posts, "limit", 2)
    monkeypatch.setattr(throttle.typing, "limit", 1)
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    stream = await streams.connect(world.editor)

    posted = [
        await world.editor.client.post(
            f"/conversations/{channel['id']}/messages", json={"body": f"message {n}"}
        )
        for n in range(3)
    ]
    await stream.send(type="typing", conversation_id=channel["id"])
    await stream.send(type="typing", conversation_id=channel["id"])
    # The stream handles its messages in order: the refusal of the second one means both were
    # counted before the request below.
    over_stream = (await stream.expect("error"))["data"]
    over_rest = await world.editor.client.post(f"/conversations/{channel['id']}/typing", json={})

    assert [response.status_code for response in posted] == [201, 201, 429]
    refused = posted[2].json()
    assert refused["code"] == "messaging.rate_limited"
    assert refused["params"] == {"retry_after": int(posted[2].headers["retry-after"])}
    assert (over_stream["request"], over_stream["code"]) == ("typing", "messaging.rate_limited")
    assert (over_rest.status_code, over_rest.json()["code"]) == (429, "messaging.rate_limited")
    # Everyone has their own allowance.
    assert (await post(peer, channel, "mine"))["body"] == "mine"


async def test_conversation_and_membership_changes_are_announced_to_its_readers(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    people = (world.owner, world.editor, peer, world.viewer)
    connected = await connect(streams, *people)

    public = await create_channel(world.editor, world.general, "Launch")
    await join(peer, public)
    await world.editor.client.patch(f"/conversations/{public['id']}", json={"topic": "Dates"})
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(peer, world.acme, world.editor)
    await world.editor.client.post(f"/conversations/{public['id']}/archive")

    frames = await received(db, connected)
    # That the person joined is told in the history of the public channel, not of the private one.
    told = [f for f in frames["owner"] if f["type"] == "message.created"]
    assert [f["data"]["message"]["system"]["event"] for f in told] == ["member.joined"]
    frames = {
        name: [f for f in got if f["type"] != "message.created"] for name, got in frames.items()
    }
    assert types(frames["owner"]) == [
        "conversation.created",
        "membership.added",
        "conversation.updated",
        "conversation.updated",
    ]
    assert types(frames["viewer"]) == []
    # Being added to the private channel is also a notification (syna.notifications).
    assert [f["type"] for f in frames["peer"]].count("notification.created") == 1
    frames["peer"] = [f for f in frames["peer"] if f["type"] != "notification.created"]
    assert [(f["type"], f["data"]["conversation"]["id"]) for f in frames["peer"]] == [
        ("conversation.created", public["id"]),
        ("membership.added", public["id"]),
        ("conversation.updated", public["id"]),
        ("membership.added", private["id"]),  # the first time they see the private channel
        ("conversation.created", direct["id"]),
        ("conversation.updated", public["id"]),
    ]
    added = frames["peer"][3]["data"]
    assert (added["user_id"], added["conversation"]["id"]) == (str(peer.id), private["id"])
    assert added["conversation"]["membership"] is None  # the same event for every reader
    assert frames["editor"][2]["data"]["conversation"]["topic"] == "Dates"
    assert frames["owner"][3]["data"]["conversation"]["archived_at"] is not None
    assert private["id"] not in str(frames["owner"])
    assert direct["id"] not in str(frames["owner"])


async def test_someone_removed_from_a_private_channel_stops_receiving_it_at_once(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    connected = await connect(streams, world.editor, peer)
    await post(world.editor, private, "while peer is a member")

    await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    await post(world.editor, private, "after peer was removed")
    await world.editor.client.post(f"/conversations/{private['id']}/typing", json={})

    frames = await received(db, connected)
    assert bodies(frames["editor"]) == ["while peer is a member", "after peer was removed"]
    assert types(frames["peer"]) == ["message.created", "membership.removed"]
    assert frames["peer"][1]["data"] == {
        "conversation_id": private["id"],
        "user_id": str(peer.id),
    }
    assert "after peer was removed" not in str(frames["peer"])


async def test_raising_the_level_of_a_channel_stops_the_events_for_those_below(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "Board")
    connected = await connect(streams, world.admin, world.editor)
    await post(world.admin, channel, "internal")

    await world.admin.client.patch(f"/conversations/{channel['id']}", json={"level_rank": 20})
    await post(world.admin, channel, "restricted")

    frames = await received(db, connected)
    assert bodies(frames["admin"]) == ["internal", "restricted"]
    # The editor is only told that what they reach changed.
    assert types(frames["editor"]) == ["message.created", "access.changed"]
    assert frames["editor"][1]["data"] == {"workspace_id": world.acme}


class _Recorder:
    """A WebSocket that records what the writer of a connection sends."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def close(self, code: int, reason: str = "") -> None:
        pass


async def _waiting(connection: Connection, type: str) -> None:
    """Wait (up to 5 seconds) until a frame of this type waits for the connection."""
    for _ in range(500):
        if any(f'"type":"{type}"' in item[1] for item in list(connection.queue._queue) if item):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"No {type} frame is waiting")


async def test_frames_waiting_for_a_slow_client_are_checked_again_after_a_revocation(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    public = await create_channel(world.editor, world.general, "Lobby", level_rank=0)
    # Two clients that read nothing: what is sent to them waits in their queue.
    slow_peer = Connection(Principal(user_id=peer.id), "hash")
    slow_viewer = Connection(Principal(user_id=world.viewer.id), "hash")
    for connection in (slow_peer, slow_viewer):
        await realtime.hub.attach(connection)
    try:
        await post(world.editor, private, "the secret plan")
        await post(world.editor, public, "the lobby plan")
        await _waiting(slow_peer, "message.created")
        await _waiting(slow_viewer, "message.created")

        removed = await world.editor.client.delete(
            f"/conversations/{private['id']}/members/{peer.id}"
        )
        raised = await world.editor.client.patch(
            f"/conversations/{public['id']}", json={"level_rank": 10}
        )
        assert (removed.status_code, raised.status_code) == (204, 200)
        await realtime.publish(db, "test.end", {}, realtime.to_users([peer.id, world.viewer.id]))
        await db.commit()
        # The peer still reads the lobby at its new level, the viewer reads neither.
        for connection, readable in ((slow_peer, ["the lobby plan"]), (slow_viewer, [])):
            # Notifications are handled in commit order: the revocations came before the end.
            await _waiting(connection, "test.end")
            assert connection.epoch > 0
            connection.queue.put_nowait(None)
            recorder = _Recorder()
            await _write(recorder, connection)
            sent = [json.loads(text) for text in recorder.sent]
            assert bodies(sent) == readable
            assert "test.end" in types(sent)
    finally:
        for connection in (slow_peer, slow_viewer):
            await realtime.hub.detach(connection)


async def test_a_suspended_member_receives_nothing_more_from_the_workspace(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    direct = await open_direct(world.editor, world.acme, peer)
    connected = await connect(streams, world.editor, peer)

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{peer.id}", json={"status": "suspended"}
    )
    await post(world.editor, channel, "in the channel")
    await post(world.editor, direct, "in the direct conversation")
    await world.editor.client.put("/auth/me/status", json={"text": "Busy"})

    frames = await received(db, connected)
    assert types(frames["peer"]) == ["access.changed"]
    assert "status.changed" in types(frames["editor"])


# --- Resume -----------------------------------------------------------------


async def test_a_client_that_reconnects_receives_what_it_missed_and_can_still_read(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    first = await streams.connect(peer)
    await post(world.editor, public, "seen live")
    cursor = (await first.expect("message.created"))["seq"]
    await first.close()

    await post(world.editor, public, "missed in public")
    await post(world.editor, private, "missed in private")
    await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    await post(world.editor, private, "never for peer")
    resumed = await streams.connect(peer, cursor=cursor)
    await post(world.editor, public, "live again")

    assert resumed.hello["data"]["resumed"] is True
    frames = (await received(db, {"peer": resumed}))["peer"]
    # What was written in the private channel while they were away is not replayed
    # once they are out of it; that they were removed is.
    assert [(f["type"], f["data"].get("message", {}).get("body")) for f in frames] == [
        ("message.created", "missed in public"),
        ("membership.removed", None),
        ("message.created", "live again"),
    ]
    assert "private" not in str(frames)


async def test_the_text_of_a_deleted_message_is_not_replayed(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    first = await streams.connect(peer)
    await post(world.editor, channel, "seen live")
    cursor = (await first.expect("message.created"))["seq"]
    await first.close()

    regretted = await post(world.editor, channel, "the password is hunter2")
    await world.editor.client.patch(
        f"/messages/{regretted['id']}", json={"body": "the password is hunter3"}
    )
    await world.editor.client.delete(f"/messages/{regretted['id']}")
    await post(world.editor, channel, "kept")
    resumed = await streams.connect(peer, cursor=cursor)

    assert resumed.hello["data"]["resumed"] is True
    frames = (await received(db, {"peer": resumed}))["peer"]
    assert [(f["type"], f["data"].get("message", {}).get("body")) for f in frames] == [
        ("message.deleted", None),
        ("message.created", "kept"),
    ]
    assert "hunter" not in str(frames)
    stored = await db.scalars(select(RealtimeEvent.payload))
    assert "hunter" not in str(stored.all())


async def test_the_earlier_text_of_an_edited_message_is_not_replayed(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    first = await streams.connect(peer)
    await post(world.editor, channel, "seen live")
    cursor = (await first.expect("message.created"))["seq"]
    await first.close()

    corrected = await post(world.editor, channel, "the password is hunter2")
    edited = await world.editor.client.patch(
        f"/messages/{corrected['id']}", json={"body": "ask me for the password"}
    )
    assert edited.status_code == 200, edited.text
    # A later event of the same message carries the text of now.
    assert (await world.editor.client.put(f"/messages/{corrected['id']}/pin")).status_code < 300
    resumed = await streams.connect(peer, cursor=cursor)

    assert resumed.hello["data"]["resumed"] is True
    frames = (await received(db, {"peer": resumed}))["peer"]
    # The message arrives as it is now, although its creation is no longer in the log.
    assert [(f["type"], f["data"]["message"]["body"]) for f in frames] == [
        ("message.updated", "ask me for the password"),
        ("message.updated", "ask me for the password"),
    ]
    stored = await db.scalars(select(RealtimeEvent.payload))
    assert "hunter2" not in str(stored.all())


async def test_status_changes_reach_exactly_the_people_who_see_the_person(
    api: Api, world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    elsewhere = await create_channel(world.admin, world.general, "elsewhere")
    stranger = await invite_guest(
        api, world.owner, world.acme, "sam@partner.example.com", elsewhere
    )
    people = (world.admin, world.outsider, world.viewer, guest, stranger)
    connected = await connect(streams, *people)
    await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")

    # The editor belongs to Acme and to the other workspace.
    await world.editor.client.put("/auth/me/status", json={"text": "Lunch", "emoji": "🍜"})
    until = datetime.now(UTC) + timedelta(hours=1)
    await world.editor.client.patch(
        "/notifications/settings", json={"paused_until": until.isoformat()}
    )
    await world.editor.client.delete("/auth/me/status")

    frames = await received(db, connected)
    for name in ("admin", "outsider", "gina"):
        statuses = [frame["data"] for frame in frames[name] if frame["type"] == "status.changed"]
        assert statuses == [
            {
                "user_id": str(world.editor.id),
                "status": {"text": "Lunch", "emoji": "🍜", "expires_at": None},
                "notifications_paused_until": None,
            },
            {
                "user_id": str(world.editor.id),
                "status": {"text": "Lunch", "emoji": "🍜", "expires_at": None},
                "notifications_paused_until": until.isoformat().replace("+00:00", "Z"),
            },
            {
                "user_id": str(world.editor.id),
                "status": None,
                "notifications_paused_until": until.isoformat().replace("+00:00", "Z"),
            },
        ], name
    for name in ("viewer", "sam"):
        assert "status.changed" not in types(frames[name]), name
    # Nothing of it is kept for a client that resumes.
    stored = await db.scalars(select(RealtimeEvent.type))
    assert not {"status.changed", "presence.changed"} & set(stored.all())


async def test_status_changes_reach_a_workspace_that_requires_two_step(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    # The owner and the admin share only Acme; the viewer has not set two-step up.
    await enrol(world.owner)
    await enrol(world.admin)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    connected = await connect(streams, world.owner, world.viewer)

    await world.admin.client.put("/auth/me/status", json={"text": "Lunch"})

    frames = await received(db, connected)
    changed = [f["data"]["user_id"] for f in frames["owner"] if f["type"] == "status.changed"]
    assert changed == [str(world.admin.id)]
    assert "status.changed" not in types(frames["viewer"])


async def test_a_guest_who_can_no_longer_read_the_channel_gets_nothing_of_its_people(
    api: Api, world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    # Raised above the guest's clearance: the membership stays, the reading does not.
    raised = await world.admin.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 20}
    )
    assert raised.status_code == 200, raised.text
    await join(world.admin, channel)
    connected = await connect(streams, world.owner, guest)

    await world.editor.client.put("/auth/me/status", json={"text": "Lunch"})
    await world.admin.client.put("/auth/me/status", json={"text": "Travelling"})

    frames = await received(db, connected)
    changed = [f["data"]["user_id"] for f in frames["owner"] if f["type"] == "status.changed"]
    assert set(changed) == {str(world.editor.id), str(world.admin.id)}
    assert "status.changed" not in types(frames["gina"])


async def test_away_by_hand_is_announced_as_presence(
    api: Api, world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    elsewhere = await create_channel(world.admin, world.general, "elsewhere")
    stranger = await invite_guest(
        api, world.owner, world.acme, "sam@partner.example.com", elsewhere
    )
    watchers = {"admin": world.admin, "gina": guest, "sam": stranger}
    connected = {name: await streams.connect(actor) for name, actor in watchers.items()}
    await streams.connect(world.editor)

    await world.editor.client.put("/auth/me/away", json={"away": True})
    await world.editor.client.put("/auth/me/away", json={"away": False})

    await realtime.publish(
        db, "test.end", {}, realtime.to_users(actor.id for actor in watchers.values())
    )
    await db.commit()
    for name, stream in connected.items():
        seen = [
            frame["data"]["presence"]
            for frame in await stream.until("test.end")
            if frame["type"] == "presence.changed"
            and frame["data"]["user_id"] == str(world.editor.id)
        ]
        expected = [] if name == "sam" else ["online", "away", "online"]
        assert seen == expected, name


async def test_presence_reaches_a_workspace_that_requires_two_step(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    # The owner and the admin share only Acme; the viewer has not set two-step up.
    await enrol(world.owner)
    await enrol(world.admin)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    watchers = {"owner": world.owner, "viewer": world.viewer}
    connected = {name: await streams.connect(actor) for name, actor in watchers.items()}
    await streams.connect(world.admin)

    await world.admin.client.put("/auth/me/away", json={"away": True})
    await world.admin.client.put("/auth/me/away", json={"away": False})

    await realtime.publish(
        db, "test.end", {}, realtime.to_users(actor.id for actor in watchers.values())
    )
    await db.commit()
    for name, stream in connected.items():
        seen = [
            frame["data"]["presence"]
            for frame in await stream.until("test.end")
            if frame["type"] == "presence.changed"
            and frame["data"]["user_id"] == str(world.admin.id)
        ]
        expected = [] if name == "viewer" else ["online", "away", "online"]
        assert seen == expected, name


async def test_a_session_without_two_step_gets_nothing_of_a_workspace_that_requires_it(
    world: World, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.owner, world.general, "Launch")
    await join(world.editor, channel)
    await enrol(world.owner)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    connected = await connect(streams, world.owner, world.editor)

    await post(world.owner, channel, "for verified sessions")

    frames = await received(db, connected)
    assert bodies(frames["owner"]) == ["for verified sessions"]
    assert frames["editor"] == []
    held = await world.editor.client.get(f"/workspaces/{world.acme}/conversations")
    assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
    assert (await world.editor.client.get(f"/conversations/{channel['id']}")).status_code == 404

    # Turning two-step verification on restarts the streams of the person.
    cursor = connected["editor"].hello["seq"]
    await enrol(world.editor)
    assert await connected["editor"].closed() == CLOSE_TRY_AGAIN
    resumed = await streams.connect(world.editor, cursor=cursor)
    assert resumed.hello["data"]["resumed"] is True
    assert (await resumed.expect("message.created"))["data"]["message"]["body"] == (
        "for verified sessions"
    )


# --- Sessions and clearance ---------------------------------------------------


async def test_lowering_a_clearance_stops_the_events_of_channels_above_it_at_once(
    world: World, peer: Actor, streams: Streams, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "Board")
    connected = await connect(streams, world.admin, peer)
    await post(world.admin, channel, "before")

    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{peer.id}", json={"clearance_rank": 0}
    )
    assert lowered.status_code == 200, lowered.text
    await post(world.admin, channel, "after")

    frames = await received(db, connected)
    assert bodies(frames["admin"]) == ["before", "after"]
    # The earlier message may also be withheld when it is delivered after the change.
    assert types(frames["peer"]) in (["message.created", "access.changed"], ["access.changed"])
    assert "after" not in bodies(frames["peer"])
    assert (await peer.client.get(f"/conversations/{channel['id']}/messages")).status_code == 404


@pytest.mark.parametrize("ended", ["that session", "the other sessions"])
async def test_ending_a_session_from_another_one_closes_its_stream_at_once(
    api: Api, world: World, streams: Streams, ended: str
) -> None:
    stream = await streams.connect(world.editor)
    other = api.client()
    login = {"email": world.editor.email, "password": PASSWORD}
    assert (await other.post("/auth/login", json=login)).status_code == 200

    if ended == "that session":
        [first] = [s for s in (await other.get("/auth/sessions")).json() if not s["current"]]
        response = await other.delete(f"/auth/sessions/{first['id']}")
    else:
        response = await other.delete("/auth/sessions")

    assert response.status_code == 204, response.text
    # Long before a heartbeat checks the sessions again.
    assert await asyncio.wait_for(stream.closed(), FRAME_TIMEOUT) == CLOSE_UNAUTHENTICATED


async def test_an_administrator_resetting_two_step_stops_the_stream_at_once(
    world: World, streams: Streams
) -> None:
    await enrol(world.editor)
    stream = await streams.connect(world.editor)

    reset = await world.owner.client.post(
        f"/instance/users/{world.editor.id}/two-step/reset", json={"password": PASSWORD}
    )

    assert reset.status_code == 204, reset.text
    assert await asyncio.wait_for(stream.closed(), FRAME_TIMEOUT) in (
        CLOSE_TRY_AGAIN,
        CLOSE_UNAUTHENTICATED,
    )
    # The sessions of the person ended with the reset: the stream does not come back.
    with pytest.raises(ConnectionClosed) as closed:
        await streams.connect(world.editor)
    assert closed.value.rcvd.code == CLOSE_UNAUTHENTICATED
