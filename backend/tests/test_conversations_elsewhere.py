"""Conversations listed outside their workspace.

Direct and group conversations are listed in every workspace their members open, and so
are the channels shown in all workspaces. Being listed elsewhere never changes who reads
them: every row is read with the access of the conversation's own workspace.

World: the editor is an editor of Acme (clearance 10) and a viewer of Other; the owner
is in both; the outsider is only in Other.
"""

import pytest

from .conftest import Actor, Api, Streams, World
from .messaging import add_member, create_channel, my_conversations, open_direct, post
from .test_guests import invite_guest


async def listed(actor: Actor, workspace_id: str) -> dict[str, dict]:
    return await my_conversations(actor, workspace_id)


async def test_direct_conversations_are_listed_in_every_workspace_of_their_people(
    world: World,
) -> None:
    direct = await open_direct(world.editor, world.acme, world.owner)
    group = await open_direct(world.editor, world.acme, world.owner, world.admin)
    await post(world.owner, direct, "hello")

    for actor in (world.editor, world.owner):
        elsewhere = await listed(actor, world.other)
        assert {direct["id"], group["id"]} <= set(elsewhere)
        row = elsewhere[direct["id"]]
        assert row["workspace_id"] == world.acme
        # The names of its people come with it: Other may not know them.
        assert {person["user_id"] for person in row["participants"]} == {
            str(world.editor.id),
            str(world.owner.id),
        }
        assert all(person["name"] for person in row["participants"])

    at_home = await listed(world.editor, world.acme)
    assert at_home[direct["id"]]["participants"] is None
    # The same unread count wherever it is listed.
    assert (
        at_home[direct["id"]]["membership"]["unread_count"]
        == (await listed(world.editor, world.other))[direct["id"]]["membership"]["unread_count"]
        == 1
    )
    # The admin is not in Other: the group is not listed to the outsider either.
    assert group["id"] not in await listed(world.outsider, world.other)


async def test_a_channel_is_listed_elsewhere_only_with_its_option(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    assert channel["show_in_all_workspaces"] is False
    assert channel["id"] not in await listed(world.editor, world.other)

    shown = await create_channel(
        world.editor, world.general, "partners", show_in_all_workspaces=True
    )
    assert shown["show_in_all_workspaces"] is True
    row = (await listed(world.editor, world.other))[shown["id"]]
    assert row["workspace_id"] == world.acme
    assert row["participants"] is None

    # Whoever manages the channel changes it later; a member who does not, cannot.
    await add_member(world.editor, channel, world.owner)
    response = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"show_in_all_workspaces": True}
    )
    assert response.status_code == 200, response.text
    assert response.json()["show_in_all_workspaces"] is True
    assert channel["id"] in await listed(world.owner, world.other)

    viewer_channel = await create_channel(world.editor, world.general, "viewers", level_rank=0)
    await add_member(world.editor, viewer_channel, world.viewer)
    response = await world.viewer.client.patch(
        f"/conversations/{viewer_channel['id']}", json={"show_in_all_workspaces": True}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "conversation.manager_required"

    response = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"show_in_all_workspaces": False}
    )
    assert response.status_code == 200, response.text
    assert channel["id"] not in await listed(world.editor, world.other)
    # Its own workspace lists it as before.
    assert channel["id"] in await listed(world.editor, world.acme)


async def test_a_personal_workspace_lists_the_conversations_shown_everywhere(
    world: World,
) -> None:
    [personal] = [
        item
        for item in (await world.editor.client.get("/workspaces")).json()
        if item["kind"] == "personal"
    ]
    direct = await open_direct(world.editor, world.acme, world.owner)
    group = await open_direct(world.editor, world.acme, world.owner, world.admin)
    shown = await create_channel(
        world.editor, world.general, "partners", show_in_all_workspaces=True
    )
    kept = await create_channel(world.editor, world.general, "launch")

    elsewhere = await listed(world.editor, personal["id"])
    assert set(elsewhere) == {direct["id"], group["id"], shown["id"]}
    assert {row["workspace_id"] for row in elsewhere.values()} == {world.acme}
    assert kept["id"] not in elsewhere
    # Nobody else is in a personal workspace: nobody else lists it.
    response = await world.owner.client.get(f"/workspaces/{personal['id']}/conversations")
    assert response.status_code == 404


async def test_who_lost_the_clearance_of_a_channel_finds_it_nowhere(world: World) -> None:
    channel = await create_channel(
        world.editor, world.general, "launch", show_in_all_workspaces=True
    )
    assert channel["id"] in await listed(world.editor, world.other)

    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )
    assert response.status_code == 200, response.text

    assert channel["id"] not in await listed(world.editor, world.other)
    assert channel["id"] not in await listed(world.editor, world.acme)
    response = await world.editor.client.get(f"/conversations/{channel['id']}")
    assert response.status_code == 404


async def test_who_lost_the_project_of_a_channel_finds_it_nowhere(world: World) -> None:
    channel = await create_channel(
        world.owner, world.general, "launch", show_in_all_workspaces=True
    )
    await add_member(world.owner, channel, world.editor)
    assert channel["id"] in await listed(world.editor, world.other)

    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"visibility": "private"}
    )
    assert response.status_code == 200, response.text

    assert channel["id"] not in await listed(world.editor, world.other)
    response = await world.editor.client.get(f"/conversations/{channel['id']}/messages")
    assert response.status_code == 404
    # The owner still reads it, from every workspace.
    assert channel["id"] in await listed(world.owner, world.other)


async def test_a_private_channel_stays_with_its_members(world: World) -> None:
    channel = await create_channel(
        world.editor, world.general, "inner", is_private=True, show_in_all_workspaces=True
    )
    assert channel["id"] in await listed(world.editor, world.other)
    # The owner is in both workspaces and could read the project: not the channel.
    assert channel["id"] not in await listed(world.owner, world.other)
    assert channel["id"] not in await listed(world.owner, world.acme)
    response = await world.owner.client.get(f"/conversations/{channel['id']}")
    assert response.status_code == 404


async def test_a_public_channel_not_joined_is_not_listed_elsewhere(world: World) -> None:
    channel = await create_channel(
        world.owner, world.general, "everyone", show_in_all_workspaces=True
    )
    # The editor reads it in Acme, but did not join it: it is in no list of theirs.
    assert channel["id"] not in await listed(world.editor, world.other)
    browse = await world.editor.client.get(f"/workspaces/{world.other}/channels")
    assert channel["id"] not in {item["id"] for item in browse.json()}


async def test_a_guest_finds_only_their_own_conversations_elsewhere(api: Api, world: World) -> None:
    shown = await create_channel(
        world.editor, world.general, "partners", show_in_all_workspaces=True
    )
    other_shown = await create_channel(
        world.editor, world.general, "internal", show_in_all_workspaces=True
    )
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", shown)
    direct = await open_direct(world.editor, world.acme, guest)
    # The guest is also a member of Other.
    await api.add(world.owner, world.other, guest, role="viewer", clearance_rank=0)

    elsewhere = await listed(guest, world.other)
    assert shown["id"] in elsewhere
    assert direct["id"] in elsewhere
    assert other_shown["id"] not in elsewhere
    assert {person["user_id"] for person in elsewhere[direct["id"]]["participants"]} == {
        str(guest.id),
        str(world.editor.id),
    }


async def test_tokens_reach_conversations_of_their_own_workspaces_only(
    api: Api, world: World
) -> None:
    direct = await open_direct(world.editor, world.acme, world.owner)
    shown = await create_channel(
        world.editor, world.general, "partners", show_in_all_workspaces=True
    )

    scoped, _ = await api.token(world.editor, workspace_id=world.other, include_conversations=True)
    response = await scoped.get(f"/workspaces/{world.other}/conversations")
    assert response.status_code == 200, response.text
    assert {direct["id"], shown["id"]}.isdisjoint(item["id"] for item in response.json())

    everywhere, _ = await api.token(world.editor, include_conversations=True)
    response = await everywhere.get(f"/workspaces/{world.other}/conversations")
    assert {direct["id"], shown["id"]} <= {item["id"] for item in response.json()}

    # A token limited to projects never reaches a direct conversation.
    limited, _ = await api.token(
        world.editor, project_ids=[world.general], include_conversations=True
    )
    response = await limited.get(f"/workspaces/{world.acme}/conversations")
    ids = {item["id"] for item in response.json()}
    assert shown["id"] in ids
    assert direct["id"] not in ids

    without, _ = await api.token(world.editor)
    response = await without.get(f"/workspaces/{world.other}/conversations")
    assert response.json() == []


async def test_events_follow_the_access_of_the_conversations_workspace(
    api: Api, world: World, streams: Streams
) -> None:
    channel = await create_channel(
        world.owner, world.general, "launch", show_in_all_workspaces=True
    )
    await add_member(world.owner, channel, world.editor)
    stream = await streams.connect(world.editor)

    await post(world.owner, channel, "first")
    frame = await stream.expect("message.created")
    assert frame["workspace_id"] == world.acme
    assert frame["data"]["message"]["conversation_id"] == channel["id"]
    row = (await listed(world.editor, world.other))[channel["id"]]
    assert row["membership"]["unread_count"] == 1

    response = await world.editor.client.post(f"/conversations/{channel['id']}/read", json={})
    assert response.status_code == 200, response.text
    assert (await listed(world.editor, world.other))[channel["id"]]["membership"][
        "unread_count"
    ] == 0
    assert (await listed(world.editor, world.acme))[channel["id"]]["membership"][
        "unread_count"
    ] == 0

    # Raised above the editor's clearance in Acme: nothing more reaches them, anywhere.
    response = await world.owner.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 20}
    )
    assert response.status_code == 200, response.text
    await post(world.owner, channel, "second")
    marker = await open_direct(world.owner, world.other, world.editor)
    await post(world.owner, marker, "after")
    while True:
        frame = await stream.expect("message.created")
        message = frame["data"]["message"]
        assert message["conversation_id"] != channel["id"], message
        if message["conversation_id"] == marker["id"]:
            break
    assert channel["id"] not in await listed(world.editor, world.other)


@pytest.mark.parametrize("kind", ["direct", "group"])
async def test_conversations_elsewhere_are_not_listed_after_leaving_their_workspace(
    world: World, kind: str
) -> None:
    others = [world.owner] if kind == "direct" else [world.owner, world.admin]
    conversation = await open_direct(world.editor, world.acme, *others)
    assert conversation["id"] in await listed(world.editor, world.other)
    response = await world.owner.client.delete(
        f"/workspaces/{world.acme}/members/{world.editor.id}"
    )
    assert response.status_code == 204, response.text
    assert conversation["id"] not in await listed(world.editor, world.other)
