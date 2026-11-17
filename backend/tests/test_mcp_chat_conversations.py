"""Conversations through the MCP server: creating channels, renaming and archiving them where
the person may, joining and leaving public channels, opening direct conversations and listing
members. Nothing that changes who can read a conversation is offered."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.db import SessionLocal
from syna.mcp.server import rate_limit
from syna.messaging.models import Conversation, ConversationMember, Message

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import add_member, create_channel, open_direct, post
from .test_mcp_conversations import revoke, token

READS = {"list_conversation_members"}
WRITES = {
    "create_channel",
    "update_channel",
    "archive_channel",
    "join_channel",
    "leave_channel",
    "open_direct_conversation",
}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture
async def rooms(world: World) -> dict:
    """A public channel the editor manages, a private one of the editor with the viewer, a
    private one the editor cannot read and a group conversation of the editor."""
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    private = await create_channel(
        world.editor, world.general, "core", is_private=True, level_rank=0
    )
    assert (await add_member(world.editor, private, world.viewer)).status_code == 200
    hidden = await create_channel(world.admin, world.general, "zeta-council", is_private=True)
    group = await open_direct(world.editor, world.acme, world.viewer, world.admin)
    return {"public": public, "private": private, "hidden": hidden, "group": group}


async def code_of(response) -> str:
    assert response.status_code >= 400, response.text
    return response.json()["code"]


async def test_the_tools_need_the_option_and_writes_a_read_write_token(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.editor)) as client:
        assert not {tool.name for tool in (await client.list_tools()).tools} & (READS | WRITES)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} >= READS | WRITES
    reader = await token(api, world.editor, include_conversations=True, read_only=True)
    async with connect(reader) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names & (READS | WRITES) == READS


async def test_creating_a_channel_follows_the_api_and_never_goes_below_the_project_default(
    api: Api, world: World, db: AsyncSession
) -> None:
    labs = await api.create_project(world.owner, world.acme, "Labs")
    rest, _ = await api.token(world.editor, include_conversations=True)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        public = await ok(client, "create_channel", project_id=world.general, name="rollout")
        private = await ok(
            client, "create_channel", project_id=world.general, name="quiet", is_private=True
        )
        above = await call(
            client, "create_channel", project_id=world.general, name="x", level_rank=20
        )
        below = await call(
            client, "create_channel", project_id=world.general, name="y", level_rank=0
        )
        taken = await call(client, "create_channel", project_id=world.general, name="rollout")
        secret = await call(client, "create_channel", project_id=world.secret, name="z")
        missing = await call(client, "create_channel", project_id=str(uuid.uuid4()), name="z")
        exempt = await call(
            client,
            "create_channel",
            project_id=world.general,
            name="w",
            exclude_from_memory=True,
        )
    channel = public.data["conversation"]
    assert (channel["name"], channel["is_private"], channel["level_rank"]) == ("rollout", False, 10)
    assert channel["can_manage"] is True
    assert private.data["conversation"]["is_private"] is True
    members = await db.scalars(
        select(ConversationMember.user_id).where(
            ConversationMember.conversation_id == uuid.UUID(private.data["conversation"]["id"])
        )
    )
    assert list(members) == [world.editor.id]
    assert above.error["code"] == "permission.level_above_clearance"
    assert below.error["code"] == "conversation.level_below_default"
    assert taken.error["code"] == "conversation.name_taken"
    assert secret.error == missing.error
    assert exempt.error["code"] == "request.invalid"
    response = await rest.post(
        f"/projects/{world.general}/channels", json={"name": "x", "level_rank": 20}
    )
    assert await code_of(response) == above.error["code"]
    response = await rest.post(f"/projects/{world.general}/channels", json={"name": "rollout"})
    assert await code_of(response) == taken.error["code"]

    # A viewer, a token capped below the default and one limited to another project.
    viewer_rest, _ = await api.token(world.viewer, include_conversations=True)
    capped = await token(api, world.editor, include_conversations=True, max_level_rank=0)
    limited = await token(api, world.editor, include_conversations=True, project_ids=[labs["id"]])
    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        as_viewer = await call(client, "create_channel", project_id=world.general, name="v")
    async with connect(capped) as client:
        as_capped = await call(client, "create_channel", project_id=world.general, name="c")
    async with connect(limited) as client:
        as_limited = await call(client, "create_channel", project_id=world.general, name="l")
    response = await viewer_rest.post(f"/projects/{world.general}/channels", json={"name": "v"})
    assert await code_of(response) == as_viewer.error["code"]
    assert as_capped.error["code"] == "permission.level_above_clearance"
    assert as_limited.error == missing.error
    names = set(await db.scalars(select(Conversation.name)))
    assert names == {"rollout", "quiet"}
    audited = (
        await db.execute(
            select(AuditEvent.details["tool"].astext, AuditEvent.target_id).where(
                AuditEvent.action == "mcp.write"
            )
        )
    ).all()
    assert sorted(tuple(row) for row in audited) == sorted(
        [
            ("create_channel", channel["id"]),
            ("create_channel", private.data["conversation"]["id"]),
        ]
    )


async def test_managers_rename_and_archive_others_are_refused_as_in_the_api(
    api: Api, world: World, rooms: dict, db: AsyncSession
) -> None:
    public = rooms["public"]["id"]
    await post(world.viewer, rooms["public"], "hi")
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        renamed = await ok(
            client,
            "update_channel",
            conversation_id=public,
            name="launch-week",
            topic="Monday",
            description="Everything about the launch",
        )
        nothing = await call(client, "update_channel", conversation_id=public)
        widen = await call(client, "update_channel", conversation_id=public, level_rank=0)
        archived = await ok(client, "archive_channel", conversation_id=public)
        unarchived = await ok(client, "archive_channel", conversation_id=public, archived=False)
        direct = await call(client, "archive_channel", conversation_id=rooms["group"]["id"])
        hidden = await call(
            client, "update_channel", conversation_id=rooms["hidden"]["id"], name="x"
        )
        missing = await call(client, "update_channel", conversation_id=str(uuid.uuid4()), name="x")
    channel = renamed.data["conversation"]
    assert (channel["name"], channel["topic"], channel["description"]) == (
        "launch-week",
        "Monday",
        "Everything about the launch",
    )
    assert nothing.error["code"] == "request.invalid"
    assert widen.error["code"] == "request.invalid"
    assert archived.data["conversation"]["archived"] is True
    assert unarchived.data["conversation"]["archived"] is False
    assert direct.error["code"] == "conversation.not_a_channel"
    assert hidden.error == missing.error
    events = set(
        await db.scalars(
            select(Message.system_event["event"].astext).where(
                Message.conversation_id == uuid.UUID(public)
            )
        )
    )
    assert "conversation.renamed" in events

    viewer_rest, _ = await api.token(world.viewer, include_conversations=True)
    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        rename = await call(client, "update_channel", conversation_id=public, name="mine")
        archive = await call(client, "archive_channel", conversation_id=public)
    response = await viewer_rest.patch(f"/conversations/{public}", json={"name": "mine"})
    assert await code_of(response) == rename.error["code"] == "conversation.manager_required"
    response = await viewer_rest.post(f"/conversations/{public}/archive")
    assert await code_of(response) == archive.error["code"]


async def test_join_and_leave_only_public_channels(
    api: Api, world: World, rooms: dict, db: AsyncSession
) -> None:
    lobby = await create_channel(world.admin, world.general, "lobby", level_rank=0)
    closed = await create_channel(world.admin, world.general, "closed", level_rank=0)
    assert (await world.admin.client.post(f"/conversations/{closed['id']}/archive")).is_success
    viewer_rest, _ = await api.token(world.viewer, include_conversations=True)
    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        joined = await ok(client, "join_channel", conversation_id=lobby["id"])
        again = await ok(client, "join_channel", conversation_id=lobby["id"])
        left = await ok(client, "leave_channel", conversation_id=lobby["id"])
        private = await call(client, "leave_channel", conversation_id=rooms["private"]["id"])
        group = await call(client, "leave_channel", conversation_id=rooms["group"]["id"])
        archived = await call(client, "join_channel", conversation_id=closed["id"])
        hidden = await call(client, "join_channel", conversation_id=rooms["hidden"]["id"])
        missing = await call(client, "join_channel", conversation_id=str(uuid.uuid4()))
    assert joined.data["conversation"]["joined"] is True
    assert again.data["conversation"]["joined"] is True
    assert left.data["left"] is True
    assert private.error["code"] == group.error["code"] == "conversation.leave_not_offered"
    assert archived.error["code"] == "conversation.archived"
    assert hidden.error == missing.error
    response = await viewer_rest.post(f"/conversations/{closed['id']}/join")
    assert await code_of(response) == archived.error["code"]
    still = set(
        await db.scalars(
            select(ConversationMember.conversation_id).where(
                ConversationMember.user_id == world.viewer.id
            )
        )
    )
    assert uuid.UUID(lobby["id"]) not in still
    assert {uuid.UUID(rooms["private"]["id"]), uuid.UUID(rooms["group"]["id"])} <= still
    tools = [
        row[0]
        for row in await db.execute(
            select(AuditEvent.details["tool"].astext)
            .where(AuditEvent.action == "mcp.write")
            .order_by(AuditEvent.created_at)
        )
    ]
    assert tools == ["join_channel", "leave_channel"]


async def test_direct_conversations_and_members(
    api: Api, world: World, rooms: dict, db: AsyncSession
) -> None:
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        opened = await ok(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(world.viewer.id)],
        )
        found = await ok(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(world.viewer.id)],
        )
        stranger = await call(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(world.outsider.id)],
        )
        crowd = await call(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(uuid.uuid4()) for _ in range(9)],
        )
        members = await ok(
            client, "list_conversation_members", conversation_id=rooms["private"]["id"]
        )
        hidden = await call(
            client, "list_conversation_members", conversation_id=rooms["hidden"]["id"]
        )
        missing = await call(client, "list_conversation_members", conversation_id=str(uuid.uuid4()))
    conversation = opened.data["conversation"]
    assert opened.data["created"] is True
    assert found.data["created"] is False
    assert found.data["conversation"]["id"] == conversation["id"]
    assert {p["name"] for p in conversation["participants"]} == {"Editor", "Viewer"}
    assert stranger.error["code"] == "conversation.participant_not_found"
    assert crowd.error["code"] == "request.invalid"
    listed = {(m["name"], m["is_manager"]) for m in members.data["members"]}
    assert listed == {("Editor", True), ("Viewer", False)}
    assert all(m["untrusted"] is True for m in members.data["members"])
    assert hidden.error == missing.error
    assert await db.scalar(select(func.count()).where(AuditEvent.action == "mcp.write")) == 1

    # A token limited to some projects reaches no direct conversation, as in the API.
    labs = await api.create_project(world.owner, world.acme, "Labs")
    fields = {"include_conversations": True, "project_ids": [labs["id"]]}
    rest, _ = await api.token(world.editor, **fields)
    async with connect(await token(api, world.editor, **fields)) as client:
        refused = await call(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(world.admin.id)],
        )
    response = await rest.post(
        f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(world.admin.id)]}
    )
    assert await code_of(response) == refused.error["code"] == "conversation.token_not_allowed"


def _arguments(world: World, rooms: dict, name: str) -> dict:
    public = rooms["public"]["id"]
    return {
        "create_channel": {"project_id": world.general, "name": "late"},
        "update_channel": {"conversation_id": public, "name": "late"},
        "archive_channel": {"conversation_id": public},
        "join_channel": {"conversation_id": rooms["lobby"]["id"]},
        "leave_channel": {"conversation_id": public},
        "open_direct_conversation": {
            "workspace_id": world.acme,
            "user_ids": [str(world.owner.id)],
        },
    }[name]


async def _state() -> tuple:
    async with SessionLocal() as session:
        conversations = (
            await session.execute(
                select(Conversation.name, Conversation.archived_at).order_by(Conversation.id)
            )
        ).all()
        members = (
            await session.execute(
                select(ConversationMember.conversation_id, ConversationMember.user_id).order_by(
                    ConversationMember.id
                )
            )
        ).all()
        audited = await session.scalar(select(func.count()).where(AuditEvent.action == "mcp.write"))
    return list(conversations), list(members), audited


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_token_revoked_while_a_write_waits_writes_nothing(
    api: Api, world: World, rooms: dict, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from syna.mcp import conversations as module

    rooms["lobby"] = await create_channel(world.admin, world.general, "lobby", level_rank=0)
    await post(world.editor, rooms["public"], "posted, so a member")
    _, created = await api.token(world.editor, include_conversations=True)
    real = module.still_authorized

    async def revoked_meanwhile(call, **kwargs):
        await revoke(created["id"])
        await real(call, **kwargs)

    monkeypatch.setattr(module, "still_authorized", revoked_meanwhile)
    before = await _state()
    async with connect(created["token"]) as client:
        await client.list_tools()
        result = await call(client, name, **_arguments(world, rooms, name))
    assert result.error["code"] == "auth.token_revoked"
    assert await _state() == before


async def test_no_conversation_tool_needs_a_browser(
    api: Api, world: World, rooms: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even with the owner's token, no tool reaches a path that grants or weakens anything."""
    from syna import permissions

    reached: list = []
    guard = permissions.ensure_browser_session

    def recording(principal) -> None:
        reached.append(principal.token_id)
        guard(principal)

    monkeypatch.setattr(permissions, "ensure_browser_session", recording)
    rooms["lobby"] = await create_channel(world.admin, world.general, "lobby", level_rank=0)
    async with connect(await token(api, world.owner, include_conversations=True)) as client:
        created = await ok(client, "create_channel", project_id=world.general, name="owned")
        mine = created.data["conversation"]["id"]
        await ok(client, "list_conversation_members", conversation_id=mine)
        await ok(client, "update_channel", conversation_id=mine, topic="t")
        await ok(client, "archive_channel", conversation_id=mine)
        await ok(client, "join_channel", conversation_id=rooms["lobby"]["id"])
        await ok(client, "leave_channel", conversation_id=rooms["lobby"]["id"])
        await ok(
            client,
            "open_direct_conversation",
            workspace_id=world.acme,
            user_ids=[str(world.viewer.id)],
        )
    assert reached == []
