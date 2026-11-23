"""Changing who is in a group conversation: adding gives the history, removing takes it back."""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.audiences import service as audiences
from syna.messaging.integration_models import Bot
from syna.messaging.models import Conversation

from .bot_support import install_bot
from .conftest import Actor, Api, Streams, World
from .messaging import create_channel, history, join, my_conversations, open_direct, post
from .test_guests import invite_guest
from .test_messaging_realtime import received, types


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def add(actor: Actor, group: dict, person: Actor, *, confirm: bool = True, expect: int = 200):
    response = await actor.client.put(
        f"/conversations/{group['id']}/members/{person.id}", json={"confirm_widening": confirm}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def group_of(world: World, peer: Actor) -> dict:
    """Editor, peer and admin, with a message that was said before anyone is added."""
    group = await open_direct(world.editor, world.acme, peer, world.admin)
    assert group["kind"] == "group"
    await post(world.editor, group, "before the owner arrived")
    return group


async def test_adding_someone_needs_a_confirmation_that_they_read_the_whole_history(
    world: World, peer: Actor
) -> None:
    group = await group_of(world, peer)

    unconfirmed = await add(world.editor, group, world.owner, confirm=False, expect=409)

    assert unconfirmed["code"] == "conversation.confirmation_required"
    assert unconfirmed["params"] == {"change": "history", "messages": 1}
    assert (await world.owner.client.get(f"/conversations/{group['id']}")).status_code == 404

    member = await add(world.editor, group, world.owner)

    assert member["user_id"] == str(world.owner.id)
    assert [m["body"] for m in (await history(world.owner, group))["items"]] == [
        "before the owner arrived"
    ]
    mine = (await my_conversations(world.owner, world.acme))[group["id"]]
    assert (mine["membership"]["unread_count"], len(mine["participant_ids"])) == (0, 4)
    # The same person again changes nothing and asks nothing.
    await add(world.editor, group, world.owner, confirm=False)


async def test_the_group_is_found_again_by_its_new_set_of_people(world: World, peer: Actor) -> None:
    group = await group_of(world, peer)
    await add(world.editor, group, world.owner)

    again = await world.editor.client.post(
        f"/workspaces/{world.acme}/direct-conversations",
        json={"user_ids": [str(p.id) for p in (peer, world.admin, world.owner)]},
    )
    old_set = await world.editor.client.post(
        f"/workspaces/{world.acme}/direct-conversations",
        json={"user_ids": [str(p.id) for p in (peer, world.admin)]},
    )

    assert (again.status_code, again.json()["id"]) == (200, group["id"])
    assert (old_set.status_code, old_set.json()["id"] != group["id"]) == (201, True)


async def test_adding_and_removing_are_told_to_the_people_concerned_and_to_the_history(
    world: World, peer: Actor, streams: Streams, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = await group_of(world, peer)
    connected = {
        "peer": await streams.connect(peer),
        "owner": await streams.connect(world.owner),
        "viewer": await streams.connect(world.viewer),
    }

    removed = asyncio.Event()
    dispatch = realtime.hub._dispatch_stored

    async def dispatch_after_removal(until=None):
        await removed.wait()
        await dispatch(until=until)

    monkeypatch.setattr(realtime.hub, "_dispatch_stored", dispatch_after_removal)
    try:
        await add(world.editor, group, world.owner)
        response = await world.editor.client.delete(
            f"/conversations/{group['id']}/members/{peer.id}"
        )
        assert response.status_code == 204, response.text
    finally:
        removed.set()
    frames = await received(db, connected)

    assert types(frames["viewer"]) == []
    # Frames are checked again when they are delivered: once removed, the peer receives
    # no message of the group, only that they left it.
    assert [f for f in frames["peer"] if f["type"] == "message.created"] == []
    assert "membership.removed" in types(frames["peer"])
    assert types(frames["owner"]).count("membership.added") == 1
    told = [
        f["data"]["message"]["system"]["event"]
        for f in frames["owner"]
        if f["type"] == "message.created"
    ]
    assert told == ["member.added", "member.removed"]
    page = await history(world.owner, group, system=True)
    assert [m["system"]["event"] for m in page["items"] if m["system"]] == [
        "member.added",
        "member.removed",
    ]


async def test_the_audience_in_the_memory_follows_the_people_of_the_group(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    group = await group_of(world, peer)

    async def audience() -> set[uuid.UUID]:
        row = await db.get_one(Conversation, uuid.UUID(group["id"]), populate_existing=True)
        return await audiences.list_audience_members(db, row.audience_id)

    await add(world.editor, group, world.owner)
    assert await audience() == {world.editor.id, peer.id, world.admin.id, world.owner.id}
    await world.editor.client.delete(f"/conversations/{group['id']}/members/{world.admin.id}")
    assert await audience() == {world.editor.id, peer.id, world.owner.id}


async def test_who_may_add_and_who_may_be_added(world: World, peer: Actor, api: Api) -> None:
    group = await group_of(world, peer)
    other = await api.join(world.owner, world.acme, "other@example.com", clearance_rank=0)
    direct = await open_direct(world.editor, world.acme, peer)

    # Only people of the group, and never a 1:1 conversation.
    assert (await add(world.owner, group, other, expect=404))["code"] == "conversation.not_found"
    assert (await add(world.editor, direct, other, expect=409))["code"] == (
        "conversation.not_a_group"
    )
    # Only members of the workspace.
    outside = await world.editor.client.put(
        f"/conversations/{group['id']}/members/{world.outsider.id}", json={"confirm_widening": True}
    )
    assert (outside.status_code, outside.json()["code"]) == (
        404,
        "conversation.participant_not_found",
    )
    # A group may be managed with a viewer's role; nobody becomes a manager of it.
    assert (await add(world.viewer, group, other, expect=404))["code"] == "conversation.not_found"
    managed = await world.editor.client.put(
        f"/conversations/{group['id']}/members/{other.id}",
        json={"is_manager": True, "confirm_widening": True},
    )
    assert (managed.status_code, managed.json()["code"]) == (409, "conversation.not_a_channel")
    # A grant: not with an access token.
    client, _ = await api.token(world.editor, include_conversations=True)
    refused = await client.put(
        f"/conversations/{group['id']}/members/{other.id}", json={"confirm_widening": True}
    )
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")


async def test_a_group_has_at_most_nine_people_and_never_the_set_of_another(
    world: World, peer: Actor, api: Api
) -> None:
    people = [
        await api.join(world.owner, world.acme, f"p{n}@example.com", clearance_rank=0)
        for n in range(6)
    ]
    group = await open_direct(world.editor, world.acme, peer, world.admin, *people[:5])
    assert len(group["participant_ids"]) == 8
    await add(world.editor, group, people[5])
    over = await add(world.editor, group, world.viewer, expect=422)
    assert (over["code"], over["params"]) == ("conversation.too_many_participants", {"max": 9})

    twin = await open_direct(world.editor, world.acme, peer, world.admin, people[0])
    other = await open_direct(world.editor, world.acme, peer, world.admin, people[0], people[1])
    taken = await add(world.editor, twin, people[1], expect=409)
    assert taken["code"] == "conversation.participants_taken"
    assert other["id"] != twin["id"]
    assert (
        len(
            (await world.editor.client.get(f"/conversations/{twin['id']}")).json()[
                "participant_ids"
            ]
        )
        == 4
    )


async def test_anyone_leaves_a_group_but_only_who_started_it_removes_others(
    world: World, peer: Actor
) -> None:
    group = await group_of(world, peer)
    await add(world.editor, group, world.owner)

    refused = await peer.client.delete(f"/conversations/{group['id']}/members/{world.owner.id}")
    assert (refused.status_code, refused.json()["code"]) == (403, "conversation.creator_required")
    left = await peer.client.post(f"/conversations/{group['id']}/leave")
    assert left.status_code == 204, left.text
    assert (await peer.client.get(f"/conversations/{group['id']}")).status_code == 404
    kicked = await world.editor.client.delete(
        f"/conversations/{group['id']}/members/{world.admin.id}"
    )
    assert kicked.status_code == 204, kicked.text

    members = await world.editor.client.get(f"/conversations/{group['id']}/members")
    assert {m["user_id"] for m in members.json()} == {str(world.editor.id), str(world.owner.id)}
    # Two people stay in it; one alone is not a conversation.
    alone = await world.owner.client.post(f"/conversations/{group['id']}/leave")
    assert (alone.status_code, alone.json()["code"]) == (409, "conversation.group_too_small")
    missing = await world.editor.client.delete(f"/conversations/{group['id']}/members/{peer.id}")
    assert (missing.status_code, missing.json()["code"]) == (404, "conversation.member_not_found")


async def test_a_guest_adds_only_people_they_share_a_conversation_with(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    await join(peer, channel)
    await join(world.admin, channel)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    group = await open_direct(guest, world.acme, world.editor, peer)

    unseen = await world.owner.client.put(
        f"/conversations/{group['id']}/members/{world.owner.id}", json={"confirm_widening": True}
    )
    assert unseen.status_code == 404
    refused = await guest.client.put(
        f"/conversations/{group['id']}/members/{world.owner.id}", json={"confirm_widening": True}
    )
    assert (refused.status_code, refused.json()["code"]) == (
        404,
        "conversation.participant_not_found",
    )
    allowed = await guest.client.put(
        f"/conversations/{group['id']}/members/{world.admin.id}", json={"confirm_widening": True}
    )
    assert allowed.status_code == 200, allowed.text


async def test_a_guest_joins_a_group_by_the_rule_of_guests_and_a_bot_never(
    api: Api, world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.admin, world.general, "project-x")
    await join(world.editor, channel)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    group = await group_of(world, peer)

    # What was said goes to someone outside the company: only who may bring guests in adds one.
    refused = await add(world.editor, group, guest, expect=403)
    assert refused["code"] == "guest.not_allowed_for_you"
    client, _ = await api.token(world.admin, include_conversations=True)
    by_token = await client.put(
        f"/conversations/{group['id']}/members/{guest.id}", json={"confirm_widening": True}
    )
    assert (by_token.status_code, by_token.json()["code"]) == (403, "auth.session_required")
    await add(world.admin, group, guest)

    bot = await install_bot(world.admin, world.acme)
    account = await db.scalar(select(Bot.user_id).where(Bot.id == uuid.UUID(bot["id"])))
    as_person = await world.admin.client.put(
        f"/conversations/{group['id']}/members/{account}", json={"confirm_widening": True}
    )
    assert (as_person.status_code, as_person.json()["code"]) == (
        404,
        "conversation.participant_not_found",
    )
