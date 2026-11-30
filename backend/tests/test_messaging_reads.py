"""Read positions, unread and mention counts, and the notifications list."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.main import app
from syna.realtime.models import RealtimeConnection

from .conftest import Actor, Api, World
from .messaging import (
    add_member,
    create_channel,
    join,
    mention,
    my_conversations,
    open_direct,
    post,
)
from .test_inbox import inbox


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def counts(actor: Actor, conversation: dict) -> tuple[int, int]:
    """``(unread_count, mention_count)`` of the actor in the conversation."""
    response = await actor.client.get(f"/conversations/{conversation['id']}")
    membership = response.json()["membership"]
    return membership["unread_count"], membership["mention_count"]


async def notifications(actor: Actor, **params) -> dict:
    response = await actor.client.get("/messaging/notifications", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def kinds(actor: Actor, **params) -> list[tuple[str, str | None]]:
    """``(kind, body of the message)`` of the actor's notifications, newest first."""
    page = await notifications(actor, **params)
    return [(item["kind"], item["message"]["body"]) for item in page["items"]]


async def prefer(actor: Actor, conversation: dict, **preferences) -> None:
    response = await actor.client.patch(
        f"/conversations/{conversation['id']}/preferences", json=preferences
    )
    assert response.status_code == 200, response.text


# --- Read state -------------------------------------------------------------


async def test_unread_counts_follow_the_read_position_of_each_person(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    before = await post(world.editor, channel, "before peer arrived")
    await join(peer, channel)
    # Someone who joins starts from the present.
    assert await counts(peer, channel) == (0, 0)

    first = await post(world.editor, channel, "one")
    second = await post(world.editor, channel, "two")
    reply = await post(world.editor, channel, "in thread", thread_root_id=first["id"])
    await post(world.editor, channel, "to all", thread_root_id=first["id"], broadcast=True)
    await post(peer, channel, "my own message")
    deleted = await post(world.editor, channel, "oops")
    await world.editor.client.delete(f"/messages/{deleted['id']}")

    # Replies kept in their thread, one's own messages and deleted ones are not unread.
    assert await counts(peer, channel) == (3, 0)
    assert await counts(world.editor, channel) == (1, 0)
    listed = (await my_conversations(peer, world.acme))[channel["id"]]
    # Seven messages, and the one that told the channel peer had joined.
    assert (listed["membership"]["unread_count"], listed["last_seq"]) == (3, 8)

    url = f"/conversations/{channel['id']}"
    partly = await peer.client.post(f"{url}/read", json={"message_id": first["id"]})
    assert partly.json() == {
        "conversation_id": channel["id"],
        "last_read_seq": first["seq"],
        "unread_count": 2,
        "mention_count": 0,
    }
    fully = await peer.client.post(f"{url}/read", json={})
    assert (fully.json()["last_read_seq"], fully.json()["unread_count"]) == (8, 0)
    back = await peer.client.post(f"{url}/unread", json={"message_id": second["id"]})
    assert (back.json()["last_read_seq"], back.json()["unread_count"]) == (second["seq"] - 1, 2)
    start = await peer.client.post(f"{url}/unread", json={"message_id": before["id"]})
    assert (start.json()["last_read_seq"], start.json()["unread_count"]) == (0, 4)

    # A read position is kept by members: reading a channel without joining keeps none.
    assert (await world.admin.client.post(f"{url}/read", json={})).status_code == 409
    unknown = await peer.client.post(f"{url}/read", json={"message_id": str(uuid.uuid4())})
    assert unknown.status_code == 404
    assert reply["seq"] == 5


# --- What notifies whom -----------------------------------------------------


async def test_same_name_channel_members_receive_only_their_own_mentions(
    world: World, andreas: tuple[Actor, Actor]
) -> None:
    other, intended = andreas
    channel = await create_channel(world.editor, world.general)
    for member in andreas:
        await join(member, channel)
    message = await post(world.editor, channel, mention(intended))

    assert await counts(intended, channel) == (1, 1)
    assert await counts(other, channel) == (1, 0)
    [notice] = (await inbox(intended))["notices"]
    assert (notice["kind"], notice["target"]["id"]) == ("mention", message["id"])
    assert (await inbox(other))["notices"] == []


async def test_mentions_notify_the_people_who_can_read_the_conversation(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await join(peer, channel)

    await post(world.editor, channel, "plain message")
    named = await post(world.editor, channel, f"{mention(peer)} {mention(world.admin)} look")
    # The viewer cannot read the channel (level), nobody but the editor reads the private one.
    await post(world.editor, channel, f"{mention(world.viewer)} {mention(world.editor)} hm")
    await post(world.editor, private, f"{mention(peer)} {mention(world.owner)} psst")

    assert await kinds(peer) == [("mention", named["body"])]
    assert await counts(peer, channel) == (3, 1)
    # Mentioned by name in a channel they can read but have not joined.
    page = await notifications(world.admin)
    assert [(item["kind"], item["actor_id"]) for item in page["items"]] == [
        ("mention", str(world.editor.id))
    ]
    assert page["unread_count"] == 1
    for actor in (world.viewer, world.owner, world.editor):
        assert await notifications(actor) == {"items": [], "has_more": False, "unread_count": 0}

    # Reading the conversation reads the notifications about what was read.
    await peer.client.post(f"/conversations/{channel['id']}/read", json={})
    page = await notifications(peer)
    assert (page["unread_count"], page["items"][0]["read_at"] is not None) == (0, True)
    assert await counts(peer, channel) == (0, 0)
    assert await kinds(peer, unread=True) == []
    await peer.client.post(
        f"/conversations/{channel['id']}/unread", json={"message_id": named["id"]}
    )
    assert await counts(peer, channel) == (2, 1)


async def test_everyone_and_here_notify_members_and_the_ones_present(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    await join(world.admin, channel)
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=peer.id))
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.admin.id, active=False))
    db.add(RealtimeConnection(hub_id=uuid.uuid4(), user_id=world.owner.id))
    await db.commit()

    await post(world.editor, channel, "[[here]] quick question")
    assert await kinds(peer) == [("mention", "[[here]] quick question")]
    assert await kinds(world.admin) == []  # away
    assert await kinds(world.owner) == []  # present, but not a member of the channel

    await post(world.editor, channel, "[[everyone]] we shipped")
    assert [kind for kind, _ in await kinds(peer)] == ["mention", "mention"]
    assert await kinds(world.admin) == [("mention", "[[everyone]] we shipped")]
    assert await kinds(world.owner) == []


async def test_the_preference_of_each_person_decides_what_notifies_them(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    for actor in (peer, world.admin, world.owner):
        await join(actor, channel)
    await prefer(peer, channel, notify="all")
    await prefer(world.admin, channel, notify="nothing")
    await prefer(world.owner, channel, notify="all", muted=True)

    await post(world.editor, channel, "plain message")
    everyone = f"{mention(peer)} {mention(world.admin)} {mention(world.owner)}"
    await post(world.editor, channel, f"{everyone} named")

    assert await kinds(peer) == [("mention", f"{everyone} named"), ("message", "plain message")]
    assert await kinds(world.admin) == []
    assert await kinds(world.owner) == []
    assert await kinds(world.editor) == []  # nobody is notified of their own messages
    assert await counts(peer, channel) == (2, 1)


async def test_direct_messages_notify_the_other_participants(world: World, peer: Actor) -> None:
    direct = await open_direct(world.editor, world.acme, peer)
    group = await open_direct(world.editor, world.acme, peer, world.viewer)
    await prefer(world.viewer, group, notify="mentions")

    await post(world.editor, direct, "hi")
    await post(peer, group, "hello both")
    await post(peer, group, f"{mention(world.viewer)} are you there?")

    assert await kinds(peer) == [("direct_message", "hi")]
    assert await kinds(world.editor) == [
        ("direct_message", f"{mention(world.viewer)} are you there?"),
        ("direct_message", "hello both"),
    ]
    assert await kinds(world.viewer) == [("mention", f"{mention(world.viewer)} are you there?")]
    assert await counts(world.viewer, group) == (2, 1)
    for actor in (world.owner, world.admin):
        assert (await notifications(actor))["items"] == []


async def test_replies_notify_the_people_who_follow_the_thread(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    for actor in (peer, world.admin, world.owner):
        await join(actor, channel)
    root = await post(world.editor, channel, "the plan")

    await post(peer, channel, "first reply", thread_root_id=root["id"])
    assert await kinds(world.editor) == [("thread_reply", "first reply")]  # the author follows
    assert await kinds(peer) == []

    await world.admin.client.put(f"/messages/{root['id']}/follow")
    await world.editor.client.delete(f"/messages/{root['id']}/follow")
    await post(
        world.owner, channel, f"second reply {mention(world.editor)}", thread_root_id=root["id"]
    )
    assert await kinds(world.admin) == [("thread_reply", f"second reply {mention(world.editor)}")]
    assert await kinds(peer) == [("thread_reply", f"second reply {mention(world.editor)}")]
    # Having stopped following does not hide a mention by name.
    assert [kind for kind, _ in await kinds(world.editor)] == ["mention", "thread_reply"]

    # Reading the channel does not read what happened inside a thread; opening it does.
    await peer.client.post(f"/conversations/{channel['id']}/read", json={})
    assert (await notifications(peer))["unread_count"] == 1
    marked = await peer.client.post(
        "/messaging/notifications/read", json={"thread_root_id": root["id"]}
    )
    assert marked.json() == {"updated": 1}
    assert (await notifications(peer))["unread_count"] == 0


async def test_an_edit_notifies_the_people_it_starts_mentioning(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    message = await post(world.editor, channel, f"ask {mention(peer)}")

    await world.editor.client.patch(
        f"/messages/{message['id']}",
        json={"body": f"ask {mention(peer)} or {mention(world.admin)} or {mention(world.viewer)}"},
    )

    assert len((await notifications(peer))["items"]) == 1
    assert [kind for kind, _ in await kinds(world.admin)] == ["mention"]
    assert await kinds(world.viewer) == []


# --- The list ---------------------------------------------------------------


async def test_the_list_shows_only_what_the_person_can_still_read(
    world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    public = await create_channel(world.editor, world.general, "Launch")
    await add_member(world.editor, private, peer)
    await join(peer, public)
    await post(world.editor, private, f"{mention(peer)} the reorg starts monday")
    kept = await post(world.editor, public, f"{mention(peer)} lunch?")
    gone = await post(world.editor, public, f"{mention(peer)} never mind")
    assert (await notifications(peer))["unread_count"] == 3

    await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    await world.editor.client.delete(f"/messages/{gone['id']}")

    page = await notifications(peer)
    assert [item["message"]["id"] for item in page["items"]] == [kept["id"]]
    assert page["unread_count"] == 1
    assert "reorg" not in str(page)
    # Coming back to the channel brings the entry back: it was hidden, not rewritten.
    await add_member(world.editor, private, peer)
    assert (await notifications(peer))["unread_count"] == 2


async def test_notifications_are_paged_and_marked_one_by_one_or_together(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    other = await create_channel(world.outsider, world.other_general, "Elsewhere")
    await join(peer, channel)
    for n in range(5):
        await post(world.editor, channel, f"{mention(peer)} {n}")

    first = await notifications(peer, limit=2)
    second = await notifications(peer, limit=2, before=first["items"][-1]["id"])
    last = await notifications(peer, limit=2, before=second["items"][-1]["id"])
    pages = [first, second, last]
    assert [[item["message"]["body"][-1] for item in page["items"]] for page in pages] == [
        ["4", "3"],
        ["2", "1"],
        ["0"],
    ]
    assert [page["has_more"] for page in pages] == [True, True, False]
    assert (await notifications(peer, workspace_id=world.other))["items"] == []
    assert len((await notifications(peer, workspace_id=world.acme))["items"]) == 5

    one = first["items"][0]
    url = f"/messaging/notifications/{one['id']}"
    assert (await peer.client.patch(url, json={"read": True})).json()["read_at"] is not None
    assert await counts(peer, channel) == (5, 4)
    assert (await peer.client.patch(url, json={"read": False})).json()["read_at"] is None
    assert (await world.editor.client.patch(url, json={"read": True})).status_code == 404
    unknown = await peer.client.get("/messaging/notifications", params={"before": channel["id"]})
    assert unknown.status_code == 404

    async def mark(**filters) -> int:
        response = await peer.client.post("/messaging/notifications/read", json=filters)
        return response.json()["updated"]

    assert await mark(conversation_id=other["id"]) == 0
    assert await mark(workspace_id=world.other) == 0
    assert await mark(message_id=one["message_id"]) == 1
    assert await mark(conversation_id=channel["id"]) == 4
    assert await mark() == 0
    assert (await notifications(peer))["unread_count"] == 0
    # Marking is always about one's own notifications.
    await post(world.editor, channel, f"{mention(peer)} again")
    stranger = await world.admin.client.post("/messaging/notifications/read", json={})
    assert stranger.json() == {"updated": 0}
    assert (await notifications(peer))["unread_count"] == 1


async def test_the_first_list_is_a_deprecated_view_of_the_notification_centre(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    await post(world.editor, channel, f"{mention(peer)} first")
    await post(world.editor, channel, f"{mention(peer)} second")
    plain, _ = await api.token(peer)
    for client, expected in [(peer.client, 2), (plain, 0)]:
        old = (await client.get("/messaging/notifications")).json()
        new = (await client.get("/notifications")).json()
        conversation = [
            item["id"] for item in new["items"] if item["source"]["type"] == "conversation"
        ]
        assert [item["id"] for item in old["items"]] == conversation
        assert old["unread_count"] == len(conversation) == expected
    schema = app.openapi()["paths"]
    assert schema["/api/v1/messaging/notifications"]["get"]["deprecated"] is True
    assert schema["/api/v1/messaging/notifications/read"]["post"]["deprecated"] is True
    assert schema["/api/v1/messaging/notifications/{notification_id}"]["patch"]["deprecated"]
