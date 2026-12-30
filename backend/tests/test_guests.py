"""Guests: people invited to some conversations only, and nothing else.

The route walk calls every route of the application as a guest and accepts a
success only on an explicit allow-list: authentication and their own account,
the conversations, the notifications and the instance description.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import _guest_endpoints
from syna.messaging import access as conversation_access
from syna.messaging import conversations as conversations_service
from syna.messaging.models import Conversation, ConversationMember
from syna.sharing.limits import public_limiter

from .bot_support import install_bot
from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .messaging import add_member, create_channel, my_conversations, open_direct, post
from .route_walk import MEMBER_FORM_AND_SITE_ROUTES, PUBLIC_FORM_AND_SITE_ROUTES, api_routes


async def invite_guest(
    api: Api, inviter: Actor, workspace_id: str, email: str, *conversations: dict, **fields
) -> Actor:
    response = await inviter.client.post(
        f"/workspaces/{workspace_id}/guests",
        json={"emails": [email], "conversation_ids": [c["id"] for c in conversations], **fields},
    )
    assert response.status_code == 201, response.text
    token = response.json()["invites"][0]["token"]
    client = api.client()
    accepted = await client.post(
        f"/auth/invites/{token}/accept", json={"name": "Gina Guest", "password": PASSWORD}
    )
    assert accepted.status_code == 200, accepted.text
    return Actor(client, uuid.UUID(accepted.json()["user"]["id"]), email)


@pytest.fixture
async def channel(world: World) -> dict:
    return await create_channel(world.editor, world.general, "project-x")


@pytest.fixture
async def guest(api: Api, world: World, channel: dict) -> Actor:
    return await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)


# --- The route walk -------------------------------------------------------------

# What a guest may call, by path template under /api/v1. Nothing else may succeed.
ALLOWED_PREFIXES = (
    "/global-messages/",
    "/auth/",
    "/notifications",
    "/conversations/",
    "/messages/",
    "/messaging/",
    "/scheduled-messages/",
    # Guests start calls too: their own Google account, for Google Meet calls.
    "/google/",
    # The pages shared with them, one by one (``test_page_grants``).
    "/shared-pages",
)
ALLOWED = {
    # The answer says nothing of what is there.
    ("POST", "/access-requests"),
    ("GET", "/health"),
    ("GET", "/instance"),
    ("GET", "/workspaces"),
    ("GET", "/workspaces/{workspace_id}"),
    ("GET", "/workspaces/{workspace_id}/conversations"),
    ("POST", "/workspaces/{workspace_id}/direct-conversations"),
    ("GET", "/workspaces/{workspace_id}/saved-messages"),
    ("GET", "/workspaces/{workspace_id}/contacts"),
    ("GET", "/workspaces/{workspace_id}/scheduled-messages"),
    ("GET", "/workspaces/{workspace_id}/emoji"),
    ("GET", "/workspaces/{workspace_id}/emoji/{emoji_id}/image"),
    # The photo of a person, served only to who sees them.
    ("GET", "/users/{user_id}/avatar"),
    ("GET", "/workspaces/{workspace_id}/sidebar"),
    ("PUT", "/workspaces/{workspace_id}/sidebar"),
    ("DELETE", "/workspaces/{workspace_id}/sidebar"),
    # The unified sidebar is the guest's own, with what the guest may open.
    ("GET", "/me/sidebar"),
    ("PUT", "/me/sidebar"),
    ("DELETE", "/me/sidebar"),
    ("GET", "/me/sidebar/contents"),
    # What the guest started writing, on their own devices only.
    ("GET", "/me/drafts"),
    ("PUT", "/me/drafts"),
    # The ids of the deleted accounts that wrote where the guest reads.
    ("GET", "/workspaces/{workspace_id}/deleted-people"),
    # Whom the guest blocked, among the people they see.
    ("GET", "/me/blocks"),
    ("PUT", "/me/blocks/{user_id}"),
    ("DELETE", "/me/blocks/{user_id}"),
    # Reporting what the guest sees; the reports themselves are for who manages the workspace.
    ("GET", "/reports/options"),
    ("POST", "/reports"),
    # Favourites are the guest's own, resolved with what the guest may open.
    ("GET", "/workspaces/{workspace_id}/favourites"),
    ("POST", "/workspaces/{workspace_id}/favourites"),
    ("DELETE", "/workspaces/{workspace_id}/favourites/{kind}/{target_id}"),
    ("PUT", "/workspaces/{workspace_id}/favourites/order"),
    ("POST", "/workspaces/{workspace_id}/favourites/restore"),
}


# Under those prefixes, but what bots, webhooks and commands are managed with, and the people
# of the workspace a guest does not see.
NOT_FOR_GUESTS = {
    ("POST", "/conversations/{conversation_id}/can-read"),
    ("PUT", "/conversations/{conversation_id}/bots/{bot_id}"),
    ("DELETE", "/conversations/{conversation_id}/bots/{bot_id}"),
    ("GET", "/conversations/{conversation_id}/webhooks"),
    ("POST", "/conversations/{conversation_id}/webhooks"),
    # They take a message out of the conversation.
    ("POST", "/messages/{message_id}/forward"),
    ("POST", "/messages/{message_id}/rows"),
    # A guest never uses the models of the workspace.
    ("POST", "/global-messages/conversations/{conversation_id}/catch-up"),
    ("GET", "/conversations/{conversation_id}/language"),
    ("POST", "/messages/{message_id}/translation"),
    ("POST", "/conversations/{conversation_id}/rewrite"),
    # How long messages are kept is for who runs the workspace.
    ("GET", "/conversations/{conversation_id}/retention"),
    ("PUT", "/conversations/{conversation_id}/retention"),
    ("POST", "/conversations/{conversation_id}/retention/preview"),
    # An approval is for the people of the workspace.
    ("POST", "/messages/{message_id}/button"),
}


def _allowed(method: str, path: str) -> bool:
    if (method, path) in NOT_FOR_GUESTS:
        return False
    return path.startswith(ALLOWED_PREFIXES) or (method, path) in ALLOWED


def test_the_routes_open_to_guests_are_exactly_the_allow_list() -> None:
    routes = [route for route in api_routes() if route.path != "/health"]
    opened = {(r.method, r.path) for r in routes if r.endpoint in _guest_endpoints}
    assert opened == {(r.method, r.path) for r in routes if _allowed(r.method, r.path)}


async def test_a_guest_reaches_nothing_beyond_the_allow_list(
    api: Api, world: World, channel: dict, guest: Actor, anonymous
) -> None:
    page = await world.editor.client.post(f"/projects/{world.general}/pages", json={"title": "Q"})
    assert page.status_code == 201, page.text
    bot = await install_bot(world.admin, world.acme)
    added = await world.editor.client.put(f"/conversations/{channel['id']}/bots/{bot['id']}")
    assert added.status_code == 200, added.text
    values = {
        "workspace_id": world.acme,
        "project_id": world.general,
        "page_id": page.json()["id"],
        "user_id": str(world.editor.id),
        "conversation_id": channel["id"],
        "bot_id": bot["id"],
    }
    refused: list[tuple[str, str, int]] = []
    succeeded: list[tuple[str, str, int]] = []
    member_only = set()
    for route in api_routes():
        if _allowed(route.method, route.path):
            continue
        body = {"json": {}} if route.method in ("POST", "PUT", "PATCH") else {}
        url = route.url(values)
        # The answers to the two callers are compared: the limit must not start between them.
        public_limiter.clear()
        response = await guest.client.request(route.method, url, **body)
        outcome = (route.method, route.path, response.status_code)
        assert response.status_code < 500, outcome
        key = (route.method, route.path)
        # Coming back from another server without having left leads to the settings, for anyone.
        if key in PUBLIC_FORM_AND_SITE_ROUTES or route.path == "/linked-servers/callback":
            public = await anonymous.request(route.method, url, **body)
            assert (response.status_code, response.content) == (public.status_code, public.content)
            continue
        if key in MEMBER_FORM_AND_SITE_ROUTES:
            assert response.status_code == 403, outcome
            assert response.json()["code"] == "permission.guest_not_allowed", outcome
            member_only.add(key)
        (succeeded if response.status_code < 400 else refused).append(outcome)
    assert not succeeded, succeeded
    assert len(refused) > 100
    assert member_only == MEMBER_FORM_AND_SITE_ROUTES
    # What bots, their tokens, events and commands and webhooks are managed with.
    managing = {
        (method, path)
        for method, path, _ in refused
        if path.startswith(("/bots", "/webhooks", "/commands/"))
        or path.endswith(("/bots", "/bots/{bot_id}", "/webhooks"))
    }
    assert {
        ("POST", "/workspaces/{workspace_id}/bots"),
        ("POST", "/bots/{bot_id}/tokens"),
        ("PUT", "/bots/{bot_id}/events"),
        ("PUT", "/bots/me/commands"),
        ("POST", "/commands/responses"),
        ("PUT", "/conversations/{conversation_id}/bots/{bot_id}"),
        ("POST", "/conversations/{conversation_id}/webhooks"),
        ("PATCH", "/webhooks/{webhook_id}"),
    } <= managing
    for method, url in [
        ("PUT", f"/conversations/{channel['id']}/bots/{bot['id']}"),
        ("POST", f"/conversations/{channel['id']}/webhooks"),
        ("GET", f"/bots/{bot['id']}/events"),
    ]:
        response = await guest.client.request(method, url, json={"name": "x"})
        assert response.json()["code"] == "permission.guest_not_allowed", (method, url)


async def test_an_account_that_is_only_a_guest_is_refused_with_a_reason(
    world: World, guest: Actor
) -> None:
    response = await guest.client.get("/search", params={"q": "anything"})
    assert response.status_code == 403
    assert response.json()["code"] == "permission.guest_not_allowed"
    created = await guest.client.post("/workspaces", json={"name": "Mine"})
    assert created.status_code == 403
    # A member somewhere is not a guest-only account: a project route answers 404.
    pages = await world.editor.client.get(f"/projects/{world.other_general}/pages")
    assert pages.status_code in (200, 404)


# --- Invitations ------------------------------------------------------------------


async def test_a_guest_joins_the_named_channel_without_a_personal_workspace(
    world: World, channel: dict, guest: Actor
) -> None:
    workspaces = (await guest.client.get("/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(world.acme, "guest")]
    assert set(await my_conversations(guest, world.acme)) == {channel["id"]}
    await post(world.editor, channel, "welcome")
    message = await post(guest, channel, "thanks")
    assert message["author_id"] == str(guest.id)
    members = (await world.editor.client.get(f"/conversations/{channel['id']}/members")).json()
    assert str(guest.id) in {member["user_id"] for member in members}
    overview = (await world.owner.client.get(f"/workspaces/{world.acme}/access")).json()
    assert overview["seats"] == {"members": 4, "guests": 1}


async def test_a_guest_sees_neither_public_channels_nor_the_directory(
    world: World, channel: dict, guest: Actor
) -> None:
    other = await create_channel(world.editor, world.general, "public-but-not-yours")
    assert (await guest.client.get(f"/conversations/{other['id']}")).status_code == 404
    assert (await guest.client.post(f"/conversations/{other['id']}/join")).status_code == 404
    assert (await guest.client.get(f"/workspaces/{world.acme}/channels")).status_code == 403
    assert (await guest.client.get(f"/workspaces/{world.acme}/members")).status_code == 403
    contacts = (await guest.client.get(f"/workspaces/{world.acme}/contacts")).json()
    assert {c["user_id"] for c in contacts} == {str(world.editor.id), str(guest.id)}
    shape = {
        "user_id",
        "name",
        "avatar_url",
        "is_guest",
        "presence",
        "status",
        "notifications_paused_until",
    }
    assert all(set(c) == shape for c in contacts)


async def test_who_invites_guests_follows_the_workspace_setting(
    api: Api, world: World, channel: dict
) -> None:
    async def invite(actor: Actor, email: str) -> int:
        response = await actor.client.post(
            f"/workspaces/{world.acme}/guests",
            json={"emails": [email], "conversation_ids": [channel["id"]]},
        )
        return response.status_code

    # The editor manages the channel, but by default only admins bring guests in.
    assert await invite(world.editor, "a@partner.example.com") == 403
    assert await invite(world.admin, "b@partner.example.com") == 201
    settings = f"/workspaces/{world.acme}/settings"
    await world.owner.client.patch(settings, json={"guests": "managers"})
    assert await invite(world.editor, "c@partner.example.com") == 201
    await world.owner.client.patch(settings, json={"guests": "off"})
    assert await invite(world.owner, "d@partner.example.com") == 403
    # The general invitation does not take the guest role.
    general = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "e@partner.example.com", "role": "guest", "clearance_rank": 0},
    )
    assert general.status_code == 422


async def test_every_member_reads_who_may_bring_guests_in(world: World, guest: Actor) -> None:
    """The conversation screens offer the invitation only to who may send it."""

    async def setting(actor: Actor) -> str | None:
        workspace = (await actor.client.get(f"/workspaces/{world.acme}")).json()
        return workspace["guests"]

    assert await setting(world.editor) == "admins"
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"guests": "managers"}
    )
    assert await setting(world.viewer) == "managers"
    listed = (await world.editor.client.get("/workspaces")).json()
    assert {w["id"]: w["guests"] for w in listed}[world.acme] == "managers"
    # A guest brings nobody in.
    assert await setting(guest) is None


async def test_a_guest_is_added_to_channels_only_within_the_rules(
    api: Api, world: World, channel: dict, guest: Actor
) -> None:
    second = await create_channel(world.editor, world.general, "second")
    # A member of a public channel can add people who could join; a guest cannot join.
    assert (await add_member(world.editor, second, guest)).status_code == 403
    assert (await add_member(world.owner, second, guest, is_manager=True)).status_code == 422
    assert (await add_member(world.owner, second, guest)).status_code == 200
    restricted = await create_channel(world.admin, world.general, "restricted", level_rank=20)
    # The guest's clearance (Internal, the level of their first channel) is below.
    assert (await add_member(world.admin, restricted, guest)).status_code == 422


async def test_guests_open_direct_conversations_only_with_people_they_know(
    world: World, channel: dict, guest: Actor
) -> None:
    assert (await open_direct(guest, world.acme, world.editor))["kind"] == "direct"
    stranger = await guest.client.post(
        f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(world.viewer.id)]}
    )
    assert stranger.status_code == 404
    # Members can still write to the guest.
    assert (await open_direct(world.viewer, world.acme, guest))["kind"] == "direct"


async def test_removing_the_last_channel_leaves_nothing_to_see(
    world: World, channel: dict, guest: Actor
) -> None:
    removed = await world.editor.client.delete(f"/conversations/{channel['id']}/members/{guest.id}")
    assert removed.status_code == 204
    assert await my_conversations(guest, world.acme) == {}
    assert (await guest.client.get(f"/conversations/{channel['id']}/messages")).status_code == 404
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{guest.id}")
    assert gone.status_code == 204
    assert (await guest.client.get("/workspaces")).json() == []


async def test_the_two_step_requirement_applies_to_guests(
    world: World, channel: dict, guest: Actor
) -> None:
    # Required by the setting: the guest has no second step.
    from syna.db import SessionLocal
    from syna.workspaces.models import Workspace

    async with SessionLocal() as session:
        workspace = await session.get(Workspace, uuid.UUID(world.acme))
        workspace.settings = {**workspace.settings, "require_two_step": True}
        await session.commit()
    response = await guest.client.get(f"/workspaces/{world.acme}/conversations")
    assert response.status_code == 403
    assert response.json()["code"] == "workspace.two_step_required"
    assert (await guest.client.get(f"/conversations/{channel['id']}")).status_code == 404


# --- Memory and the assistant ----------------------------------------------------------


async def test_guests_are_readers_of_their_conversation_with_no_content_access(
    db, world: World, guest: Actor
) -> None:
    private = await create_channel(world.admin, world.general, "private", is_private=True)
    assert (await add_member(world.admin, private, guest)).status_code == 200
    conversation = await db.get(Conversation, uuid.UUID(private["id"]))
    readers = await conversation_access.readers(db, conversation, [guest.id, world.viewer.id])
    assert readers == {guest.id}
    # Whatever is computed from the access of the readers is empty for a guest.
    principal = await db.execute(permissions.access_scope(permissions.Principal(user_id=guest.id)))
    assert principal.all() == []
    # The audience of the channel in the memory leaves the guest out.
    from syna.audiences import service as audiences

    members = await audiences.list_audience_members(db, conversation.audience_id)
    assert guest.id not in members
    assert world.admin.id in members


async def test_a_guest_never_becomes_the_manager_of_a_private_channel(
    world: World, guest: Actor
) -> None:
    private = await create_channel(world.admin, world.general, "small", is_private=True)
    assert (await add_member(world.admin, private, guest)).status_code == 200
    left = await world.admin.client.post(f"/conversations/{private['id']}/leave")
    assert left.status_code == 204
    members = (await guest.client.get(f"/conversations/{private['id']}/members")).json()
    assert [(m["user_id"], m["is_manager"]) for m in members] == [(str(guest.id), False)]


# --- Becoming a member -------------------------------------------------------------------


async def test_converting_a_guest_states_what_they_gain_and_needs_confirmation(
    api: Api, world: World, channel: dict, guest: Actor
) -> None:
    url = f"/workspaces/{world.acme}/guests/{guest.id}/conversion"
    preview = await world.owner.client.get(url, params={"role": "viewer", "clearance_rank": 0})
    assert preview.status_code == 200, preview.text
    assert [p["id"] for p in preview.json()["projects"]] == [world.general]
    unconfirmed = await world.owner.client.post(url, json={"role": "viewer", "clearance_rank": 0})
    assert unconfirmed.status_code == 409
    assert (await world.editor.client.post(url, json={})).status_code in (403, 422)
    done = await world.owner.client.post(
        url, json={"role": "viewer", "clearance_rank": 0, "confirm": True}
    )
    assert done.status_code == 200, done.text
    workspaces = (await guest.client.get("/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(world.acme, "viewer")]
    assert (await guest.client.get(f"/workspaces/{world.acme}/channels")).status_code == 200
    events = await api.audit(world.owner, world.acme, action="member.convert_guest")
    assert events[0]["metadata"]["to"] == "viewer"
    # A member never becomes a guest through a role change.
    demote = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"role": "guest"}
    )
    assert demote.status_code == 409


async def test_the_audience_preview_counts_the_guests_of_the_channel(
    world: World, channel: dict, guest: Actor
) -> None:
    url = f"/conversations/{channel['id']}/audience-preview"
    same = (await world.editor.client.get(url)).json()
    assert (same["gained_readers"], same["lost_readers"]) == (0, 0)
    assert same["new_readers"] == same["current_readers"]
    # Made private, the channel keeps its members, the guest among them.
    private = (await world.editor.client.get(url, params={"is_private": True})).json()
    assert private["new_readers"] == 2
    # Above the guest's clearance, the guest is among those who lose it.
    raised = (await world.admin.client.get(url, params={"level_rank": 20})).json()
    lowered_for = raised["current_readers"] - raised["new_readers"]
    assert raised["lost_readers"] == lowered_for
    assert raised["lost_readers"] >= 1


async def test_a_token_never_converts_a_guest(
    api: Api, world: World, channel: dict, guest: Actor
) -> None:
    # A token is not a person at a browser: converting a guest gives them projects.
    client, _ = await api.token(world.owner, include_conversations=True)
    url = f"/workspaces/{world.acme}/guests/{guest.id}/conversion"
    response = await client.post(url, json={"role": "admin", "clearance_rank": 20, "confirm": True})
    assert response.status_code == 403
    assert response.json()["code"] == "auth.session_required"
    workspaces = (await guest.client.get("/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(world.acme, "guest")]


async def test_a_token_never_brings_a_guest_into_a_conversation(
    api: Api, world: World, channel: dict, guest: Actor
) -> None:
    # Public channel, lowest level: still a grant to someone outside the company.
    client, _ = await api.token(world.owner, include_conversations=True)
    public = await create_channel(world.owner, world.general, "open", level_rank=0)
    invited = await client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": ["new@partner.example.com"], "conversation_ids": [public["id"]]},
    )
    assert (invited.status_code, invited.json()["code"]) == (403, "auth.session_required")
    added = await client.put(
        f"/conversations/{public['id']}/members/{guest.id}", json={"is_manager": False}
    )
    assert (added.status_code, added.json()["code"]) == (403, "auth.session_required")
    assert set(await my_conversations(guest, world.acme)) == {channel["id"]}
    # A member is still added by a token to a public channel they could join.
    member = await client.put(
        f"/conversations/{public['id']}/members/{world.viewer.id}", json={"is_manager": False}
    )
    assert member.status_code == 200, member.text


async def _invitation(inviter: Actor, workspace_id: str, email: str, *conversations: dict) -> str:
    response = await inviter.client.post(
        f"/workspaces/{workspace_id}/guests",
        json={"emails": [email], "conversation_ids": [c["id"] for c in conversations]},
    )
    assert response.status_code == 201, response.text
    return response.json()["invites"][0]["token"]


async def _no_longer_valid(api: Api, token: str, email: str) -> None:
    client = api.client()
    shown = await client.get(f"/auth/invites/{token}")
    accepted = await client.post(
        f"/auth/invites/{token}/accept", json={"name": "Gina Guest", "password": PASSWORD}
    )
    for response in (shown, accepted):
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "invite.not_found"
        assert response.json()["detail"] == "This invitation is no longer valid"
    # No account was created.
    signed_in = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert signed_in.status_code == 401


async def test_acceptance_keeps_a_valid_grant_for_a_trashed_channel(api: Api, world: World) -> None:
    project = await api.create_project(world.owner, world.acme, "Projects in review")
    active = await create_channel(world.owner, world.general, "welcome")
    hidden = await create_channel(world.owner, project["id"], "planning", is_private=True)
    token = await _invitation(world.owner, world.acme, "guest@example.com", active, hidden)
    endpoint = f"/trash/project/{project['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": project["name"]})).is_success

    client = api.client()
    accepted = await client.post(
        f"/auth/invites/{token}/accept", json={"name": "Gina Guest", "password": PASSWORD}
    )
    assert accepted.is_success, accepted.text
    assert (await client.get(f"/conversations/{active['id']}")).is_success
    hidden_url = f"/conversations/{hidden['id']}"
    assert (await client.get(hidden_url)).status_code == 404
    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    assert (await client.get(hidden_url)).is_success


async def test_acceptance_skips_channels_made_private_since_the_invitation(
    api: Api, world: World
) -> None:
    public = await create_channel(world.admin, world.general, "was-public")
    private = await create_channel(world.admin, world.general, "inner", is_private=True)
    token = await _invitation(world.admin, world.acme, "gina@partner.example.com", public, private)
    closed = await world.admin.client.patch(
        f"/conversations/{public['id']}", json={"is_private": True}
    )
    assert closed.status_code == 200, closed.text
    client = api.client()
    accepted = await client.post(
        f"/auth/invites/{token}/accept", json={"name": "Gina Guest", "password": PASSWORD}
    )
    assert accepted.status_code == 200, accepted.text
    guest = Actor(client, uuid.UUID(accepted.json()["user"]["id"]), "gina@partner.example.com")
    # The channel that was private when invited, not the one closed since.
    assert set(await my_conversations(guest, world.acme)) == {private["id"]}

    # An invitation left with nothing to grant creates no account.
    lonely = await create_channel(world.admin, world.general, "lonely")
    token = await _invitation(world.admin, world.acme, "paul@partner.example.com", lonely)
    await world.admin.client.patch(f"/conversations/{lonely['id']}", json={"is_private": True})
    await _no_longer_valid(api, token, "paul@partner.example.com")


async def test_acceptance_grants_nothing_once_guests_are_off_or_the_inviter_cannot(
    api: Api, world: World, channel: dict
) -> None:
    settings = f"/workspaces/{world.acme}/settings"
    token = await _invitation(world.admin, world.acme, "a@partner.example.com", channel)
    assert (await world.owner.client.patch(settings, json={"guests": "off"})).status_code == 200
    await _no_longer_valid(api, token, "a@partner.example.com")
    await world.owner.client.patch(settings, json={"guests": "admins"})
    # Invited by an admin who is an editor now: only admins bring guests in.
    token = await _invitation(world.admin, world.acme, "b@partner.example.com", channel)
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert demoted.status_code == 200, demoted.text
    await _no_longer_valid(api, token, "b@partner.example.com")


# --- Group conversations ----------------------------------------------------------


async def test_a_guest_is_invited_to_a_group_conversation(api: Api, world: World) -> None:
    group = await open_direct(world.owner, world.acme, world.editor, world.admin)
    await post(world.editor, group, "before the guest")
    email = "gina@partner.example.com"
    body = {"emails": [email], "conversation_ids": [group["id"]]}

    # The history goes to someone outside: confirmed, by who may bring guests in.
    response = await world.owner.client.post(f"/workspaces/{world.acme}/guests", json=body)
    assert response.status_code == 409
    assert response.json()["code"] == "conversation.confirmation_required"
    assert response.json()["params"]["messages"] == 1
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/guests", json={**body, "confirm_history": True}
    )
    assert response.status_code == 403

    guest = await invite_guest(api, world.owner, world.acme, email, group, confirm_history=True)
    mine = await my_conversations(guest, world.acme)
    assert group["id"] in mine
    assert str(guest.id) in mine[group["id"]]["participant_ids"]
    response = await guest.client.get(f"/conversations/{group['id']}/messages")
    assert response.status_code == 200
    assert "before the guest" in [item["body"] for item in response.json()["items"]]
    # The people of the group are now the guest's contacts, and nobody else.
    contacts = await guest.client.get(f"/workspaces/{world.acme}/contacts")
    assert {item["user_id"] for item in contacts.json()} == {
        str(guest.id),
        str(world.owner.id),
        str(world.editor.id),
        str(world.admin.id),
    }


async def test_a_direct_conversation_takes_no_guest_invitation(world: World) -> None:
    direct = await open_direct(world.owner, world.acme, world.editor)
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={
            "emails": ["gina@partner.example.com"],
            "conversation_ids": [direct["id"]],
            "confirm_history": True,
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "guest.not_a_channel"


async def test_a_full_group_takes_no_guest(api: Api, world: World) -> None:
    people = [await api.join(world.owner, world.acme, f"p{i}@example.com") for i in range(7)]
    group = await open_direct(world.owner, world.acme, world.editor, *people)
    assert len(group["participant_ids"]) == 9
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={
            "emails": ["gina@partner.example.com"],
            "conversation_ids": [group["id"]],
            "confirm_history": True,
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "conversation.too_many_participants"


@pytest.mark.parametrize("kind", ["channel", "group"])
async def test_acceptance_waits_for_the_inviter_leaving_and_grants_nothing(
    api: Api, world: World, db: AsyncSession, kind: str
) -> None:
    if kind == "channel":
        inviter, stays = world.admin, {world.owner.id}
        conversation = await create_channel(inviter, world.general, "inner", is_private=True)
        assert (await add_member(inviter, conversation, world.owner)).status_code == 200
    else:
        inviter, stays = world.owner, {world.editor.id, world.admin.id}
        conversation = await open_direct(inviter, world.acme, world.editor, world.admin)
    email = "gina@partner.example.com"
    response = await inviter.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": [email], "conversation_ids": [conversation["id"]], "confirm_history": True},
    )
    assert response.status_code == 201, response.text
    token = response.json()["invites"][0]["token"]
    # The inviter leaves while the acceptance arrives, after its first check.
    access = await conversation_access.require_access(
        db, inviter.principal, uuid.UUID(conversation["id"])
    )
    await conversations_service.remove_member(db, access, inviter.id)
    client = api.client()
    request = asyncio.create_task(
        client.post(f"/auth/invites/{token}/accept", json={"name": "Gina", "password": PASSWORD})
    )
    await wait_until_blocked(request)
    await db.commit()
    accepted = await request

    assert accepted.status_code == 404, accepted.text
    assert accepted.json()["code"] == "invite.not_found"
    assert accepted.json()["detail"] == "This invitation is no longer valid"
    assert await db.scalar(select(User.id).where(User.email == email)) is None
    members = await db.scalars(
        select(ConversationMember.user_id).where(
            ConversationMember.conversation_id == uuid.UUID(conversation["id"])
        )
    )
    assert set(members) == stays


async def test_conversion_preview_excludes_private_page_count(world: World, guest: Actor) -> None:
    result = await world.editor.client.post(
        f"/projects/{world.general}/pages",
        json={"private": True, "title": "Notes", "level_rank": 0},
    )
    assert result.status_code == 201
    preview = await world.owner.client.get(
        f"/workspaces/{world.acme}/guests/{guest.id}/conversion",
        params={"role": "viewer", "clearance_rank": 0},
    )
    assert preview.status_code == 200
    assert preview.json()["pages"] == 0
