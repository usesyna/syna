"""Conversations: channels and their settings, members, direct conversations, and who
reaches them."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.messaging.models import Conversation

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, my_conversations, open_direct
from .migration_support import run_migration
from .test_guests import invite_guest


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    """A second editor of Acme with the same clearance as the editor."""
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def reachable(client: AsyncClient, conversation: dict) -> list[int]:
    """Status of everything someone could try on a conversation itself."""
    cid = conversation["id"]
    requests = [
        client.get(f"/conversations/{cid}"),
        client.get(f"/conversations/{cid}/members"),
        client.get(f"/conversations/{cid}/audience-preview"),
        client.post(f"/conversations/{cid}/join"),
        client.patch(f"/conversations/{cid}", json={"topic": "mine now"}),
        client.patch(f"/conversations/{cid}/preferences", json={"muted": True}),
        client.post(f"/conversations/{cid}/archive"),
        client.post(f"/conversations/{cid}/leave"),
        client.put(f"/conversations/{cid}/members/{uuid.uuid4()}", json={}),
    ]
    return [(await request).status_code for request in requests]


async def assert_hidden(actor: Actor, workspace_id: str, conversation: dict) -> None:
    """The conversation does not exist for the actor: no endpoint or list shows it."""
    assert set(await reachable(actor.client, conversation)) == {404}
    listed = await actor.client.get(
        f"/workspaces/{workspace_id}/conversations", params={"include_archived": True}
    )
    browsed = await actor.client.get(f"/workspaces/{workspace_id}/channels")
    for response in (listed, browsed):
        if response.status_code == 200:
            assert conversation["id"] not in [item["id"] for item in response.json()]
        else:
            assert response.status_code == 404


# --- Channels ---------------------------------------------------------------


async def test_an_editor_creates_a_channel_and_manages_it(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch", topic="Q3 launch")

    assert (channel["kind"], channel["is_private"], channel["name"]) == ("channel", False, "Launch")
    assert (channel["project_id"], channel["level_rank"]) == (world.general, 10)  # project default
    assert channel["exclude_from_memory"] is False
    assert channel["participant_ids"] is None
    assert channel["can_manage"] is True
    assert channel["membership"]["is_manager"] is True
    assert (channel["membership"]["notify"], channel["membership"]["muted"]) == ("mentions", False)
    assert list(await my_conversations(world.editor, world.acme)) == [channel["id"]]
    [event] = await api.audit(world.owner, world.acme, action="conversation.create")
    assert event["target_id"] == channel["id"]
    assert event["metadata"] == {
        "kind": "channel",
        "is_private": False,
        "project_id": world.general,
        "level_rank": 10,
        "exclude_from_memory": False,
    }


async def test_creating_a_channel_needs_the_editor_role_and_a_level_within_clearance(
    api: Api, world: World
) -> None:
    async def create(client: AsyncClient, project_id: str = world.general, **fields):
        return await client.post(f"/projects/{project_id}/channels", json={"name": "x", **fields})

    read_only, _ = await api.token(world.editor, read_only=True)

    assert (await create(world.viewer.client, level_rank=0)).status_code == 403
    assert (await create(world.editor.client, level_rank=20)).status_code == 403
    assert (await create(world.admin.client, level_rank=30)).status_code == 403
    assert (await create(world.admin.client, level_rank=15)).status_code == 422
    assert (await create(world.editor.client, name=" ")).status_code == 422
    assert (await create(world.editor.client, world.secret)).status_code == 404
    assert (await create(world.outsider.client)).status_code == 404
    assert (await create(read_only)).status_code == 403
    assert (await create(world.admin.client, level_rank=20)).status_code == 201


async def test_a_public_channel_is_open_to_the_project_up_to_its_level(world: World) -> None:
    public = await create_channel(world.editor, world.general, "announcements", level_rank=0)
    internal = await create_channel(world.editor, world.general, "team")
    restricted = await create_channel(world.admin, world.general, "board", level_rank=20)
    secret = await create_channel(world.owner, world.secret, "secret-project")

    async def browsed(actor: Actor) -> set[str]:
        response = await actor.client.get(f"/workspaces/{world.acme}/channels")
        assert response.status_code == 200
        return {item["name"] for item in response.json()}

    assert await browsed(world.viewer) == {"announcements"}
    assert await browsed(world.editor) == {"announcements", "team"}
    assert await browsed(world.admin) == {"announcements", "team", "board", "secret-project"}
    assert await browsed(world.owner) == {"announcements", "team", "board", "secret-project"}
    assert (
        await world.outsider.client.get(f"/workspaces/{world.acme}/channels")
    ).status_code == 404
    for actor, hidden in (
        (world.viewer, [internal, restricted, secret]),
        (world.editor, [restricted, secret]),
        (world.outsider, [public, internal, restricted, secret]),
    ):
        for conversation in hidden:
            await assert_hidden(actor, world.acme, conversation)

    # Reading does not need a membership; joining is one click.
    seen = (await world.viewer.client.get(f"/conversations/{public['id']}")).json()
    assert (seen["membership"], seen["can_manage"]) == (None, False)
    await join(world.viewer, public)
    assert public["id"] in await my_conversations(world.viewer, world.acme)
    assert internal["id"] not in await my_conversations(world.admin, world.acme)
    members = (await world.editor.client.get(f"/conversations/{public['id']}/members")).json()
    assert [(member["user_id"], member["is_manager"]) for member in members] == [
        (str(world.editor.id), True),
        (str(world.viewer.id), False),
    ]


async def test_browsing_channels_filters_by_name_and_project(world: World) -> None:
    await create_channel(world.owner, world.general, "Design reviews")
    await create_channel(world.owner, world.general, "Percent 100%")
    await create_channel(world.owner, world.secret, "Design secrets")
    await create_channel(world.owner, world.general, "Zebra")

    async def names(actor: Actor, **params) -> list[str]:
        response = await actor.client.get(f"/workspaces/{world.acme}/channels", params=params)
        return [item["name"] for item in response.json()]

    assert await names(world.owner, q="design") == ["Design reviews", "Design secrets"]
    assert await names(world.owner, q="100%") == ["Percent 100%"]
    assert await names(world.owner, q="%") == ["Percent 100%"]
    assert await names(world.owner, q="_") == []
    assert await names(world.owner, project_id=world.secret) == ["Design secrets"]
    assert await names(world.editor, q="DESIGN") == ["Design reviews"]
    assert await names(world.owner, limit=2, offset=2) == ["Percent 100%", "Zebra"]


# --- Private channels -------------------------------------------------------


async def test_a_private_channel_name_clash_does_not_reveal_the_channel(
    world: World, peer: Actor
) -> None:
    await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await create_channel(world.editor, world.general, "Town hall")

    async def create(actor: Actor, name: str) -> int:
        response = await actor.client.post(
            f"/projects/{world.general}/channels", json={"name": name}
        )
        return response.status_code

    assert await create(world.editor, "reorg") == 409  # they can see it
    assert await create(peer, "town HALL") == 409
    assert await create(peer, "Reorg") == 201  # as if the private one did not exist
    assert await create(world.owner, "Reorg") == 409  # the public one peer just created


async def test_members_of_a_private_channel_must_reach_its_project_and_level(
    world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    hidden_project = await create_channel(world.owner, world.secret, "Deal", is_private=True)

    assert (await add_member(world.editor, private, world.viewer)).status_code == 422
    assert (await add_member(world.owner, hidden_project, world.editor)).status_code == 422
    assert (await add_member(world.editor, private, world.outsider)).status_code == 422
    assert (await add_member(world.editor, private, peer)).status_code == 200
    assert (await peer.client.get(f"/conversations/{private['id']}")).status_code == 200

    # A member whose clearance drops below the level of the channel stops reading it.
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{peer.id}", json={"clearance_rank": 0}
    )
    await assert_hidden(peer, world.acme, private)


async def test_private_channels_grow_only_through_their_managers(
    world: World, peer: Actor, api: Api
) -> None:
    third = await api.join(world.owner, world.acme, "third@example.com", clearance_rank=10)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    public = await create_channel(world.editor, world.general, "Lunch")
    # An admin reads the events of a private channel in the audit log as one of its members.
    await add_member(world.editor, private, world.admin)
    await add_member(world.editor, private, peer)

    assert (await add_member(peer, private, third)).status_code == 403
    assert (await add_member(peer, private, peer, is_manager=True)).status_code == 403
    assert (await add_member(third, public, peer)).status_code == 403  # not a member yet
    await join(peer, public)
    assert (await add_member(peer, public, third)).status_code == 200  # anyone could join anyway
    assert (await add_member(peer, public, third, is_manager=True)).status_code == 403
    assert (await add_member(world.editor, private, peer, is_manager=True)).status_code == 200
    assert (await add_member(peer, private, third)).status_code == 200

    removed = await third.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    assert removed.status_code == 403
    removed = await peer.client.delete(f"/conversations/{private['id']}/members/{third.id}")
    assert removed.status_code == 204
    await assert_hidden(third, world.acme, private)
    missing = await peer.client.delete(f"/conversations/{private['id']}/members/{third.id}")
    assert missing.status_code == 404
    actions = [
        (event["action"], event["metadata"].get("user_id"), event["metadata"].get("via"))
        for event in await api.audit(world.admin, world.acme, target_type="conversation")
        if event["target_id"] == private["id"] and "member" in event["action"]
    ]
    assert actions == [
        ("conversation_member.remove", str(third.id), "remove"),
        ("conversation_member.add", str(third.id), "add"),
        ("conversation_member.change_role", str(peer.id), None),
        ("conversation_member.add", str(peer.id), "add"),
        ("conversation_member.add", str(world.admin.id), "add"),
    ]


async def test_a_private_channel_keeps_a_manager_while_it_has_members(
    api: Api, world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    await add_member(world.editor, private, world.admin)
    cid = private["id"]

    async def managers() -> set[str]:
        members = await world.admin.client.get(f"/conversations/{cid}/members")
        return {member["user_id"] for member in members.json() if member["is_manager"]}

    # The last manager cannot step down, but can leave: the longest-standing member takes over.
    demoted = await add_member(world.editor, private, world.editor)
    assert (demoted.status_code, demoted.json()["code"]) == (409, "conversation.last_manager")
    assert (await world.editor.client.post(f"/conversations/{cid}/leave")).status_code == 204
    await assert_hidden(world.editor, world.acme, private)
    assert await managers() == {str(peer.id)}
    [event] = await api.audit(world.admin, world.acme, action="conversation_member.change_role")
    assert event["metadata"]["user_id"] == str(peer.id)
    assert event["metadata"]["via"] == "succession"

    # The same when the last manager is removed from the workspace.
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")
    assert removed.status_code == 204, removed.text
    assert await managers() == {str(world.admin.id)}

    # The last person to leave archives it: nobody could open it any more.
    assert (await world.admin.client.post(f"/conversations/{cid}/leave")).status_code == 204
    await assert_hidden(world.admin, world.acme, private)


async def test_a_channel_made_private_without_a_manager_is_managed_by_who_closed_it(
    world: World,
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    cid = channel["id"]
    # A public channel can be left without a manager: the admins of the project manage it.
    assert (await world.editor.client.post(f"/conversations/{cid}/leave")).status_code == 204

    closed = await world.admin.client.patch(f"/conversations/{cid}", json={"is_private": True})

    assert closed.status_code == 200, closed.text
    members = (await world.admin.client.get(f"/conversations/{cid}/members")).json()
    assert [(member["user_id"], member["is_manager"]) for member in members] == [
        (str(world.admin.id), True)
    ]


async def test_a_private_channel_left_empty_by_a_workspace_removal_is_archived(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    private = await create_channel(peer, world.general, "Reorg", is_private=True)

    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")

    assert removed.status_code == 204, removed.text
    conversation = await db.get_one(Conversation, uuid.UUID(private["id"]))
    assert conversation.archived_at is not None


# --- Settings ---------------------------------------------------------------


async def test_channel_settings_belong_to_its_managers_and_project_admins(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    url = f"/conversations/{channel['id']}"

    assert (await peer.client.patch(url, json={"topic": "mine"})).status_code == 403
    assert (await peer.client.post(f"{url}/archive")).status_code == 403
    assert (await peer.client.get(f"{url}/audience-preview")).status_code == 403
    updated = await world.editor.client.patch(
        url, json={"name": "Launch Q3", "topic": "Dates", "description": "Everything launch"}
    )
    by_admin = await world.admin.client.patch(url, json={"exclude_from_memory": True})

    assert updated.status_code == 200
    assert (updated.json()["name"], updated.json()["topic"]) == ("Launch Q3", "Dates")
    assert by_admin.status_code == 200  # an admin of the project, without being a member
    assert by_admin.json()["exclude_from_memory"] is True
    assert by_admin.json()["can_manage"] is True
    events = {
        event["action"]: event["metadata"]
        for event in await api.audit(world.owner, world.acme, target_type="conversation")
    }
    assert events["conversation.update"]["fields"] == ["name", "topic", "description"]
    assert "Launch Q3" not in str(events)
    assert "Everything launch" not in str(events)
    assert events["conversation.change_memory"]["exclude_from_memory"] is True


async def test_lowering_the_level_or_going_public_is_explicit_and_audited(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.admin, world.general, "Board", level_rank=20)
    url = f"/conversations/{channel['id']}"

    preview = (await world.admin.client.get(f"{url}/audience-preview?level_rank=10")).json()
    refused = await world.admin.client.patch(url, json={"level_rank": 10})
    assert preview == {
        "current_readers": 2,  # the owner and the admin
        "new_readers": 4,
        "gained_readers": 2,  # the editor and their peer
        "lost_readers": 0,
        "messages": 0,
        "widening": True,
    }
    assert refused.status_code == 409
    assert (refused.json()["code"], refused.json()["params"]) == (
        "conversation.confirmation_required",
        {"change": "level"},
    )
    await assert_hidden(world.editor, world.acme, channel)

    lowered = await world.admin.client.patch(url, json={"level_rank": 10, "confirm_widening": True})
    assert lowered.json()["level_rank"] == 10
    assert (await world.editor.client.get(url)).status_code == 200

    # Raising is not a widening, but nobody raises above their own clearance.
    assert (await world.admin.client.patch(url, json={"level_rank": 30})).status_code == 403
    assert (await world.admin.client.patch(url, json={"level_rank": 15})).status_code == 422
    assert (await world.admin.client.patch(url, json={"level_rank": 20})).status_code == 200
    await assert_hidden(world.editor, world.acme, channel)

    # Private to public shows the history to the whole project: explicit as well.
    private = (await world.admin.client.patch(url, json={"is_private": True})).json()
    assert private["is_private"] is True
    await assert_hidden(world.owner, world.acme, channel)
    assert (await world.admin.client.patch(url, json={"is_private": False})).status_code == 409
    public = await world.admin.client.patch(
        url, json={"is_private": False, "confirm_widening": True}
    )
    assert public.json()["is_private"] is False
    assert (await world.owner.client.get(url)).status_code == 200

    changes = [
        (event["action"], event["metadata"]["from"], event["metadata"]["to"])
        for event in await api.audit(world.owner, world.acme, target_type="conversation")
        if event["metadata"].get("widening") is not None
    ]
    assert changes == [
        ("conversation.change_visibility", "private", "public"),
        ("conversation.change_visibility", "public", "private"),
        ("conversation.change_level", 10, 20),
        ("conversation.change_level", 20, 10),
    ]


async def test_only_a_member_makes_a_channel_private(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")

    # The admin manages the channel but would lock themselves out.
    refused = await world.admin.client.patch(
        f"/conversations/{channel['id']}", json={"is_private": True}
    )

    assert refused.status_code == 409


async def test_an_archived_channel_stays_readable_but_closed(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    url = f"/conversations/{channel['id']}"

    archived = await world.editor.client.post(f"{url}/archive")

    assert archived.json()["archived_at"] is not None
    assert (await peer.client.get(url)).json()["archived_at"] is not None
    assert (await peer.client.post(f"{url}/join")).status_code == 409
    assert await my_conversations(world.editor, world.acme) == {}
    browsed = await world.editor.client.get(f"/workspaces/{world.acme}/channels")
    assert browsed.json() == []
    listed = await world.editor.client.get(
        f"/workspaces/{world.acme}/conversations", params={"include_archived": True}
    )
    assert [item["id"] for item in listed.json()] == [channel["id"]]

    restored = await world.editor.client.post(f"{url}/unarchive")
    assert restored.json()["archived_at"] is None
    assert (await peer.client.post(f"{url}/join")).status_code == 200


async def test_each_person_chooses_what_a_conversation_notifies(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    url = f"/conversations/{channel['id']}/preferences"

    assert (await peer.client.patch(url, json={"muted": True})).status_code == 409  # not joined
    await join(peer, channel)
    updated = await peer.client.patch(url, json={"notify": "all", "muted": True})

    assert updated.status_code == 200
    assert (updated.json()["membership"]["notify"], updated.json()["membership"]["muted"]) == (
        "all",
        True,
    )
    mine = (await my_conversations(world.editor, world.acme))[channel["id"]]["membership"]
    assert (mine["notify"], mine["muted"]) == ("mentions", False)
    assert (await peer.client.patch(url, json={"notify": "loud"})).status_code == 422


# --- Direct conversations ---------------------------------------------------


async def test_there_is_one_direct_conversation_per_set_of_people(
    api: Api, world: World, peer: Actor
) -> None:
    url = f"/workspaces/{world.acme}/direct-conversations"
    first = await world.editor.client.post(url, json={"user_ids": [str(peer.id)]})
    again = await world.editor.client.post(url, json={"user_ids": [str(peer.id)]})
    reverse = await peer.client.post(url, json={"user_ids": [str(world.editor.id)]})

    assert (first.status_code, again.status_code, reverse.status_code) == (201, 200, 200)
    direct = first.json()
    assert again.json()["id"] == reverse.json()["id"] == direct["id"]
    assert (direct["kind"], direct["is_private"]) == ("direct", True)
    assert (direct["project_id"], direct["level_rank"], direct["name"]) == (None, None, None)
    assert set(direct["participant_ids"]) == {str(world.editor.id), str(peer.id)}
    assert direct["membership"]["notify"] == "all"
    assert direct["can_manage"] is False

    group = await open_direct(world.editor, world.acme, peer, world.viewer)
    same_group = await open_direct(world.viewer, world.acme, world.editor, peer)
    notes = await open_direct(world.editor, world.acme)
    assert (group["kind"], group["id"]) == ("group", same_group["id"])
    assert (notes["kind"], notes["participant_ids"]) == ("direct", [str(world.editor.id)])
    assert len({direct["id"], group["id"], notes["id"]}) == 3
    assert set(await my_conversations(peer, world.acme)) == {direct["id"], group["id"]}

    async def open_with(*user_ids: str) -> int:
        return (await world.editor.client.post(url, json={"user_ids": list(user_ids)})).status_code

    assert await open_with(str(world.outsider.id)) == 404
    assert await open_with(*[str(world.owner.id)] * 9) == 422
    for path, payload in (("", {"topic": "x"}), ("/archive", None), ("/leave", None)):
        method = world.editor.client.patch if payload else world.editor.client.post
        response = await method(f"/conversations/{direct['id']}{path}", json=payload)
        assert response.status_code == 409
    assert (await add_member(world.editor, direct, world.viewer)).status_code == 409
    # Who talks to whom is not a matter for the audit log of the workspace.
    assert "conversation" not in str(await api.audit(world.owner, world.acme))


# --- Revocation -------------------------------------------------------------


async def test_a_suspended_member_loses_every_conversation_until_reactivated(
    world: World, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)

    async def suspend(suspended: bool) -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{peer.id}",
            json={"status": "suspended" if suspended else "active"},
        )
        assert response.status_code == 200

    await suspend(True)
    for conversation in (public, private, direct):
        await assert_hidden(peer, world.acme, conversation)
    # Nobody opens a conversation with someone who has no access either.
    reopened = await world.editor.client.post(
        f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(peer.id)]}
    )
    assert reopened.status_code == 404

    await suspend(False)
    assert set(await my_conversations(peer, world.acme)) == {private["id"], direct["id"]}


async def test_a_deactivated_account_reaches_nothing(world: World, peer: Actor, api: Api) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    token, _ = await api.token(peer, include_conversations=True)
    assert (await token.get(f"/conversations/{private['id']}")).status_code == 200

    await world.owner.client.patch(f"/instance/users/{peer.id}", json={"is_active": False})

    assert (await peer.client.get(f"/conversations/{private['id']}")).status_code == 401
    assert (await token.get(f"/conversations/{private['id']}")).status_code == 401


# --- Access tokens ----------------------------------------------------------


async def test_a_token_reaches_conversations_only_with_the_conversations_option(
    api: Api, world: World, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    direct = await open_direct(world.editor, world.acme, peer)
    plain, _ = await api.token(world.editor)
    conversational, _ = await api.token(world.editor, include_conversations=True)

    async def statuses(client: AsyncClient) -> list[int]:
        return [
            (await client.get(f"/conversations/{conversation['id']}")).status_code
            for conversation in (public, private, direct)
        ]

    async def listed(client: AsyncClient) -> set[str]:
        response = await client.get(f"/workspaces/{world.acme}/conversations")
        return {item["id"] for item in response.json()}

    assert await statuses(plain) == [404, 404, 404]
    assert await listed(plain) == set()
    channels = await plain.get(f"/workspaces/{world.acme}/channels")
    assert (channels.status_code, channels.json()) == (200, [])
    assert await statuses(conversational) == [200, 200, 200]
    assert await listed(conversational) == {public["id"], private["id"], direct["id"]}
    # Without the option a token does not create what it could not read afterwards.
    for is_private in (False, True):
        created = await plain.post(
            f"/projects/{world.general}/channels", json={"name": "Mine", "is_private": is_private}
        )
        assert (created.status_code, created.json()["code"]) == (
            403,
            "conversation.token_not_allowed",
        )
    opened = await plain.post(
        f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(peer.id)]}
    )
    made_private = await plain.patch(f"/conversations/{public['id']}", json={"is_private": True})
    assert (opened.status_code, made_private.status_code) == (403, 404)


async def test_token_limits_narrow_the_conversations_it_reaches(
    api: Api, world: World, peer: Actor
) -> None:
    public = await create_channel(world.owner, world.general, "Launch")
    low = await create_channel(world.owner, world.general, "Lobby", level_rank=0)
    elsewhere = await create_channel(world.owner, world.secret, "Deal", is_private=True)
    direct = await open_direct(world.owner, world.acme, peer)
    everything = (public, low, elsewhere, direct)

    async def reached(**limits) -> list[int]:
        client, _ = await api.token(world.owner, include_conversations=True, **limits)
        return [
            (await client.get(f"/conversations/{conversation['id']}")).status_code
            for conversation in everything
        ]

    assert await reached() == [200, 200, 200, 200]
    assert await reached(workspace_id=world.acme) == [200, 200, 200, 200]
    assert await reached(workspace_id=world.other) == [404, 404, 404, 404]
    # A direct conversation has no project and no level: a token limited to some
    # projects or capped to a level stays out of it.
    assert await reached(project_ids=[world.general]) == [200, 200, 404, 404]
    assert await reached(max_level_rank=0) == [404, 200, 404, 404]
    assert await reached(project_ids=[world.secret], max_level_rank=10) == [404, 404, 200, 404]


async def test_a_token_cannot_grant_access_or_weaken_a_protection(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch", level_rank=10)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    excluded = await create_channel(
        world.editor, world.general, "Offsite", exclude_from_memory=True
    )
    await join(peer, channel)
    token, _ = await api.token(world.editor, include_conversations=True)

    async def refused(response) -> None:
        assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")

    def settings(conversation: dict, **payload: object):
        return token.patch(f"/conversations/{conversation['id']}", json=payload)

    # Lowering a level, going public, putting it back into the memory.
    await refused(await settings(channel, level_rank=0, confirm_widening=True))
    await refused(await settings(private, is_private=False, confirm_widening=True))
    await refused(await settings(excluded, exclude_from_memory=False))
    # Adding someone to a private channel, making someone a manager.
    await refused(await token.put(f"/conversations/{private['id']}/members/{peer.id}", json={}))
    await refused(
        await token.put(
            f"/conversations/{channel['id']}/members/{peer.id}", json={"is_manager": True}
        )
    )
    # Switching the memory of direct conversations back on, for the workspace.
    owner_token, _ = await api.token(world.owner)
    url = f"/workspaces/{world.acme}/settings"
    assert (await world.owner.client.patch(url, json={"index_direct_messages": False})).is_success
    await refused(await owner_token.patch(url, json={"index_direct_messages": True}))

    # Nothing changed.
    current = (await world.editor.client.get(f"/conversations/{channel['id']}")).json()
    assert current["level_rank"] == 10
    members = await world.editor.client.get(f"/conversations/{channel['id']}/members")
    assert [m["is_manager"] for m in members.json() if m["user_id"] == str(peer.id)] == [False]
    assert (await peer.client.get(f"/conversations/{private['id']}")).status_code == 404

    # What narrows or only uses what the person may do stays open to the token.
    low = await create_channel(world.editor, world.general, "Lobby", level_rank=0)
    assert (await settings(low, level_rank=10, topic="Launch plans")).status_code == 200
    assert (await settings(channel, exclude_from_memory=True)).status_code == 200
    assert (await settings(channel, is_private=True)).status_code == 200
    public = await create_channel(world.owner, world.general, "Hall")
    assert (await token.post(f"/conversations/{public['id']}/join")).status_code == 200
    message = await token.post(f"/conversations/{public['id']}/messages", json={"body": "hi"})
    assert message.status_code == 201, message.text
    reacted = await token.put(f"/messages/{message.json()['id']}/reactions/%F0%9F%91%8D")
    assert reacted.status_code in (200, 204), reacted.text
    added = await token.put(f"/conversations/{public['id']}/members/{peer.id}", json={})
    assert added.status_code == 200, added.text
    assert (await token.get(f"/conversations/{public['id']}/messages")).status_code == 200
    # A browser session does all of it.
    lowered = await world.editor.client.patch(
        f"/conversations/{private['id']}", json={"is_private": False, "confirm_widening": True}
    )
    assert lowered.status_code == 200, lowered.text


async def test_a_token_creates_no_channel_below_the_default_level_of_the_project(
    api: Api, world: World
) -> None:
    """A channel below the level the project gives its content is open to people that
    content is not: a person at a browser chooses that, as they do to lower a level."""
    token, _ = await api.token(world.editor, include_conversations=True)
    url = f"/projects/{world.general}/channels"
    refused = await token.post(url, json={"name": "lobby", "level_rank": 0})
    assert refused.status_code == 403
    assert refused.json()["code"] == "conversation.level_below_default"
    assert refused.json()["params"] == {"default_level_rank": 10}
    listed = await world.editor.client.get(f"/workspaces/{world.acme}/channels")
    assert listed.json() == []

    # At the default or without a level, the token creates it.
    for name, level in (("plain", None), ("default", 10)):
        created = await token.post(url, json={"name": name, "level_rank": level})
        assert created.status_code == 201, created.text
        assert created.json()["level_rank"] == (level or 10)
    # A browser session keeps the choice.
    assert (await create_channel(world.editor, world.general, "lobby", level_rank=0))[
        "level_rank"
    ] == 0


async def test_a_token_does_not_bring_a_returning_person_back_into_a_direct_conversation(
    api: Api, world: World, peer: Actor
) -> None:
    direct = await open_direct(world.editor, world.acme, peer)
    assert (
        await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")
    ).status_code == 204
    await api.add(world.owner, world.acme, peer)
    token, _ = await api.token(world.editor, include_conversations=True)
    url = f"/workspaces/{world.acme}/direct-conversations"

    again = await token.post(url, json={"user_ids": [str(peer.id)]})

    assert (again.status_code, again.json()["code"]) == (403, "auth.session_required")
    assert (await peer.client.get(f"/conversations/{direct['id']}")).status_code == 404
    reopened = await world.editor.client.post(url, json={"user_ids": [str(peer.id)]})
    assert (reopened.status_code, reopened.json()["id"]) == (200, direct["id"])
    assert (await peer.client.get(f"/conversations/{direct['id']}")).status_code == 200


async def test_the_audit_log_shows_a_conversation_only_to_who_can_read_it(
    api: Api, world: World, peer: Actor, db: AsyncSession
) -> None:
    board = await create_channel(world.owner, world.general, "Board", level_rank=30)
    private = await create_channel(world.admin, world.general, "Reorg", is_private=True)
    await add_member(world.admin, private, peer)
    hidden = await create_channel(world.editor, world.general, "Hidden", is_private=True)
    await add_member(world.editor, hidden, peer)
    lobby = await create_channel(world.admin, world.general, "Lobby", level_rank=0)
    renamed = await world.admin.client.patch(
        f"/conversations/{lobby['id']}", json={"name": "Quiet room", "is_private": True}
    )
    assert renamed.status_code == 200, renamed.text

    def about(events: list[dict], conversation: dict) -> list[str]:
        return [e["action"] for e in events if e["target_id"] == conversation["id"]]

    admin_log = await api.audit(world.admin, world.acme)
    owner_log = await api.audit(world.owner, world.acme)
    # Names are content: no event carries one, whoever reads the log.
    for name in ("Board", "Reorg", "Hidden", "Lobby", "Quiet room"):
        assert name not in str(admin_log + owner_log)
    # The admin is cleared to 20 and is a member of their two private channels only.
    assert about(admin_log, board) == []
    assert about(admin_log, hidden) == []
    assert about(admin_log, private) == ["conversation_member.add", "conversation.create"]
    assert "conversation.change_visibility" in about(admin_log, lobby)
    # The owner reads every public channel and no private one.
    assert about(owner_log, board) == ["conversation.create"]
    assert about(owner_log, private) == about(owner_log, hidden) == about(owner_log, lobby) == []
    assert "conversation_member" not in str([e["action"] for e in owner_log])

    # Names stored before are removed from the log.
    db.add(
        AuditEvent(
            workspace_id=uuid.UUID(world.acme),
            action="conversation.update",
            target_type="conversation",
            target_id=board["id"],
            outcome="success",
            details={"fields": ["name"], "name": {"from": "Board", "to": "Council"}},
        )
    )
    await db.commit()
    await run_migration("6de54ee98627")
    [stored] = await api.audit(world.owner, world.acme, action="conversation.update")
    assert stored["metadata"] == {"fields": ["name"]}


async def test_every_member_reads_whether_direct_messages_are_indexed_but_not_the_settings(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)

    async def seen(actor: Actor) -> list[object]:
        one = await actor.client.get(f"/workspaces/{world.acme}")
        listed = await actor.client.get("/workspaces")
        return [
            one.json()["index_direct_messages"],
            next(w for w in listed.json() if w["id"] == world.acme)["index_direct_messages"],
        ]

    for actor in (world.owner, world.admin, world.editor, world.viewer):
        assert await seen(actor) == [True, True]
    assert (await world.viewer.client.get(f"/workspaces/{world.acme}/settings")).status_code == 403
    off = {"index_direct_messages": False}
    assert (
        await world.owner.client.patch(f"/workspaces/{world.acme}/settings", json=off)
    ).is_success

    for actor in (world.owner, world.admin, world.editor, world.viewer):
        assert await seen(actor) == [False, False]
    # A guest is never in an audience of the memory: nothing to tell them.
    assert await seen(guest) == [None, None]
