"""Whether the people about to be mentioned can read a conversation: yes or no, for the
members of the workspace the caller can already see."""

import uuid

import pytest

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, open_direct
from .test_guests import invite_guest


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def can_read(
    actor: Actor, conversation: dict, *people: Actor | uuid.UUID, expect: int = 200
) -> dict[str, bool]:
    ids = [str(p.id if isinstance(p, Actor) else p) for p in people]
    response = await actor.client.post(
        f"/conversations/{conversation['id']}/can-read", json={"user_ids": ids}
    )
    assert response.status_code == expect, response.text
    if expect != 200:
        return {}
    return {item["user_id"]: item["can_read"] for item in response.json()["people"]}


async def test_a_public_channel_is_read_by_those_who_reach_its_project_and_level(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch", level_rank=10)

    answer = await can_read(
        world.editor, channel, world.viewer, peer, world.admin, world.owner, world.outsider
    )

    # The viewer's clearance is below the level of the channel; the outsider is no member.
    assert answer == {
        str(world.viewer.id): False,
        str(peer.id): True,
        str(world.admin.id): True,
        str(world.owner.id): True,
    }
    assert list(answer) == [str(p.id) for p in (world.viewer, peer, world.admin, world.owner)]


async def test_private_channels_and_direct_conversations_are_read_by_their_members_alone(
    world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    everyone = (world.owner, world.admin, world.viewer, peer, world.editor)

    assert await can_read(world.editor, private, *everyone) == {
        str(world.owner.id): False,
        str(world.admin.id): False,
        str(world.viewer.id): False,
        str(peer.id): True,
        str(world.editor.id): True,
    }
    assert await can_read(peer, direct, *everyone) == {
        str(world.owner.id): False,
        str(world.admin.id): False,
        str(world.viewer.id): False,
        str(peer.id): True,
        str(world.editor.id): True,
    }


async def test_guests_read_only_the_channels_they_were_added_to(api: Api, world: World) -> None:
    inside = await create_channel(world.editor, world.general, "project-x")
    elsewhere = await create_channel(world.editor, world.general, "project-y")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", inside)

    assert await can_read(world.editor, inside, guest) == {str(guest.id): True}
    assert await can_read(world.editor, elsewhere, guest) == {str(guest.id): False}


async def test_people_who_are_not_members_are_not_answered_and_the_caller_must_read_it(
    world: World, peer: Actor, api: Api
) -> None:
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    stranger = uuid.uuid4()

    assert await can_read(world.editor, private, world.outsider, stranger) == {}
    assert await can_read(world.editor, private, world.editor, world.editor) == {
        str(world.editor.id): True
    }
    # Someone who cannot read the conversation learns nothing about who can.
    assert await can_read(peer, private, world.editor, expect=404) == {}
    assert await can_read(world.admin, private, world.editor, expect=404) == {}
    unknown = {"id": str(uuid.uuid4())}
    assert await can_read(world.editor, unknown, world.editor, expect=404) == {}
    too_many = [str(uuid.uuid4()) for _ in range(101)]
    response = await world.editor.client.post(
        f"/conversations/{private['id']}/can-read", json={"user_ids": too_many}
    )
    assert response.status_code == 422
    # A token without the conversations option does not reach it.
    client, _ = await api.token(world.editor)
    refused = await client.post(
        f"/conversations/{private['id']}/can-read", json={"user_ids": [str(world.editor.id)]}
    )
    assert refused.status_code == 404
