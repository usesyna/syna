"""Taking part in conversations through the MCP server, message by message: reading one with
what it refers to, editing and deleting one's own, reacting, pinning, saving and marking as
read. Each tool does what the messaging API lets the same token do, through the same
services, and nothing more."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.config import get_settings
from syna.db import SessionLocal
from syna.mcp.server import rate_limit
from syna.messaging import assistant, messages
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationMember,
    Message,
    MessageReaction,
    MessageRevision,
    SavedMessage,
)

from .conftest import Api, World
from .database_support import create_database
from .mcp_support import call, connect, ok
from .messaging import create_channel, join, post
from .search_support import note
from .test_mcp_conversations import revoke, token
from .test_messaging_assistant import ASK, FakeResponder, answer_all
from .test_whiteboards_nesting import board

READS = {"get_message"}
WRITES = {
    "edit_message",
    "delete_message",
    "react_to_message",
    "pin_message",
    "save_message",
    "mark_conversation_read",
}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


@pytest.fixture
async def chat(world: World) -> dict:
    """A public channel the editor manages, with a message of the editor and one of the
    viewer, and a private channel of the admin the editor cannot read."""
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    hidden = await create_channel(world.admin, world.general, "zeta-council", is_private=True)
    mine = await post(world.editor, public, "first draft")
    theirs = await post(world.viewer, public, "looks good")
    secret = await post(world.admin, hidden, "zephyr acquisition")
    return {"public": public, "hidden": hidden, "mine": mine, "theirs": theirs, "secret": secret}


async def mcp_writes(db: AsyncSession) -> list[tuple[str, str, str]]:
    rows = await db.execute(
        select(AuditEvent.details["tool"].astext, AuditEvent.target_type, AuditEvent.target_id)
        .where(AuditEvent.action == "mcp.write")
        .order_by(AuditEvent.created_at)
    )
    await db.commit()
    return [tuple(row) for row in rows]


async def rest_code(response) -> str:
    assert response.status_code >= 400, response.text
    return response.json()["code"]


def arguments(chat: dict, name: str) -> dict:
    """Arguments for each write tool that change something in the public channel."""
    theirs = chat["theirs"]["id"]
    return {
        "get_message": {"message_id": theirs},
        "edit_message": {"message_id": chat["mine"]["id"], "text": "second draft"},
        "delete_message": {"message_id": chat["mine"]["id"]},
        "react_to_message": {"message_id": theirs, "emoji": "👍"},
        "pin_message": {"message_id": theirs},
        "save_message": {"message_id": theirs},
        "mark_conversation_read": {"conversation_id": chat["public"]["id"]},
    }[name]


async def state(conversation_id: str) -> tuple:
    """Everything the write tools may change in a conversation, read from a fresh session."""
    async with SessionLocal() as session:
        conversation = uuid.UUID(conversation_id)
        bodies = (
            await session.execute(
                select(Message.body, Message.deleted_at, Message.pinned_at)
                .where(Message.conversation_id == conversation)
                .order_by(Message.seq)
            )
        ).all()
        in_conversation = select(Message.id).where(Message.conversation_id == conversation)
        reactions = await session.scalar(
            select(func.count()).where(MessageReaction.message_id.in_(in_conversation))
        )
        saved = await session.scalar(
            select(func.count()).where(SavedMessage.message_id.in_(in_conversation))
        )
        positions = (
            await session.execute(
                select(ConversationMember.user_id, ConversationMember.last_read_seq)
                .where(ConversationMember.conversation_id == conversation)
                .order_by(ConversationMember.user_id)
            )
        ).all()
        audited = await session.scalar(select(func.count()).where(AuditEvent.action == "mcp.write"))
    return (list(bodies), reactions, saved, list(positions), audited)


# --- The catalogue -----------------------------------------------------------


async def test_the_tools_need_the_option_and_writes_a_read_write_token(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert not names & (READS | WRITES)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names >= READS | WRITES
    reader = await token(api, world.editor, include_conversations=True, read_only=True)
    async with connect(reader) as client:
        listed = (await client.list_tools()).tools
        names = {tool.name for tool in listed}
        assert names & (READS | WRITES) == READS
        refused = await call(client, "pin_message", message_id=str(uuid.uuid4()))
        assert refused.error["code"] == "tool.not_found"


# --- Reading one message -----------------------------------------------------


async def test_a_message_comes_with_its_references_as_the_person_may_see_them(
    api: Api, world: World, chat: dict, db: AsyncSession
) -> None:
    readable = await note(db, world.editor, world.general, "Seal guide", "Replace the seals")
    restricted = await note(db, world.admin, world.general, "Merger memo", "x", level_rank=20)
    tasks = await create_database(world.editor, world.general, "Tasks")
    roadmap = await board(world.editor, world.general, "Roadmap sketch")
    upload = await world.viewer.client.post(
        f"/conversations/{chat['public']['id']}/attachments",
        files={"file": ("plan.txt", b"the whole plan")},
    )
    body = (
        f"see [[memory:{readable.id}]] [[memory:{restricted.id}]] [[page:{tasks['id']}]] "
        f"[[whiteboard:{roadmap['id']}]] [[user:{world.editor.id}]] "
        f"[[channel:{chat['hidden']['id']}]]"
    )
    message = await post(world.viewer, chat["public"], body, attachment_ids=[upload.json()["id"]])

    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        found = await ok(client, "get_message", message_id=message["id"])
        hidden = await call(client, "get_message", message_id=chat["secret"]["id"])
        missing = await call(client, "get_message", message_id=str(uuid.uuid4()))

    assert found.data["message"]["text"] == body
    assert found.data["message"]["author"]["name"] == "Viewer"
    references = {(r["type"], str(r["id"])): r for r in found.data["references"]}
    assert references[("memory", str(readable.id))]["title"] == "Seal guide"
    assert references[("memory", str(restricted.id))]["state"] == "restricted"
    assert references[("memory", str(restricted.id))]["title"] is None
    assert references[("page", tasks["id"])]["kind"] == "database"
    assert references[("whiteboard", roadmap["id"])]["title"] == "Roadmap sketch"
    assert references[("user", str(world.editor.id))]["title"] == "Editor"
    assert references[("channel", chat["hidden"]["id"])]["state"] == "restricted"
    assert all(reference["untrusted"] is True for reference in found.data["references"])
    [attachment] = found.data["message"]["attachments"]
    assert (attachment["name"], attachment["type"], attachment["size"]) == (
        "plan.txt",
        "text/plain",
        len(b"the whole plan"),
    )
    dump = found.dump()
    assert "Merger" not in dump
    assert "zeta-council" not in dump
    assert "the whole plan" not in dump
    assert found.text.startswith("[untrusted content]")
    assert hidden.error == missing.error
    assert hidden.error["code"] == "message.not_found"
    # The messaging API refuses the same token the same way.
    rest, _ = await api.token(world.editor, include_conversations=True)
    response = await rest.get(f"/messages/{chat['secret']['id']}")
    assert await rest_code(response) == hidden.error["code"]


async def test_withheld_answers_and_system_messages_are_what_they_are(
    api: Api, world: World, chat: dict, db: AsyncSession
) -> None:
    conversation = await db.get_one(Conversation, uuid.UUID(chat["public"]["id"]))
    # An answer whose sources were never recorded is withheld from everyone.
    answer = await messages.create_message(
        db,
        conversation,
        None,
        body="the merger closes friday",
        author_kind=AuthorKind.ASSISTANT,
        thread_root_id=uuid.UUID(chat["theirs"]["id"]),
    )
    await db.commit()
    joined = await db.scalar(
        select(Message.id).where(
            Message.conversation_id == conversation.id, Message.author_kind == AuthorKind.SYSTEM
        )
    )
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        withheld = await ok(client, "get_message", message_id=str(answer.id))
        system = await ok(client, "get_message", message_id=str(joined))
    assert withheld.data["message"]["withheld"] is True
    assert withheld.data["message"]["text"] == ""
    assert withheld.data["references"] == []
    assert "merger" not in withheld.dump()
    assert "withheld" in withheld.text
    assert system.data["message"]["author"]["kind"] == "system"
    assert system.data["message"]["event"] == "member.joined"
    assert system.data["message"]["text"] == ""


# --- Editing and deleting ----------------------------------------------------


async def test_the_person_edits_and_deletes_only_their_own_messages(
    api: Api, world: World, chat: dict, db: AsyncSession
) -> None:
    mine, theirs = chat["mine"]["id"], chat["theirs"]["id"]
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        edited = await ok(client, "edit_message", message_id=mine, text="second draft")
        not_mine = await call(client, "edit_message", message_id=theirs, text="mine now")
        # The editor manages the channel: the API would let them delete it, an agent may not.
        moderated = await call(client, "delete_message", message_id=theirs)
        hidden = await call(client, "delete_message", message_id=chat["secret"]["id"])
        deleted = await ok(client, "delete_message", message_id=mine)
        too_long = await call(client, "edit_message", message_id=theirs, text="x" * 40_001)

    assert edited.data["message"]["text"] == "second draft"
    assert edited.data["message"]["edited_at"] is not None
    assert not_mine.error["code"] == "message.not_author"
    assert moderated.error["code"] == "message.delete_not_allowed"
    assert hidden.error["code"] == "message.not_found"
    assert deleted.data["deleted"] is True
    assert too_long.error["code"] == "request.invalid"
    rows = dict(
        (
            await db.execute(
                select(Message.id, Message.deleted_at).where(
                    Message.id.in_([uuid.UUID(mine), uuid.UUID(theirs)])
                )
            )
        ).all()
    )
    assert rows[uuid.UUID(mine)] is not None
    assert rows[uuid.UUID(theirs)] is None
    assert (await db.get_one(Message, uuid.UUID(theirs))).body == "looks good"
    # Deleting takes the earlier texts with it.
    assert await db.scalar(select(func.count()).select_from(MessageRevision)) == 0
    assert await mcp_writes(db) == [
        ("edit_message", "conversation", chat["public"]["id"]),
        ("delete_message", "conversation", chat["public"]["id"]),
    ]
    # The messaging API refuses the same token the same way.
    rest, _ = await api.token(world.editor, include_conversations=True)
    response = await rest.patch(f"/messages/{theirs}", json={"body": "mine now"})
    assert await rest_code(response) == not_mine.error["code"]
    viewer_rest, _ = await api.token(world.viewer, include_conversations=True)
    other = await post(world.editor, chat["public"], "keep this")
    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        refused = await call(client, "delete_message", message_id=other["id"])
    response = await viewer_rest.delete(f"/messages/{other['id']}")
    assert await rest_code(response) == refused.error["code"] == "message.delete_not_allowed"


async def test_a_text_client_sees_where_a_message_is_and_its_reactions(
    api: Api, world: World, chat: dict
) -> None:
    theirs, public = chat["theirs"]["id"], chat["public"]["id"]
    editor = await token(api, world.editor, include_conversations=True)
    async with connect(editor, structured=False) as client:
        reacted = await ok(client, "react_to_message", message_id=theirs, emoji="👍")
        read = await ok(client, "get_message", message_id=theirs)
    assert "[reactions: 👍1*]" in reacted.text
    # A message read alone says its conversation: post_message takes it to reply there.
    assert f"id={theirs} conversation={public}" in read.text


# --- Reactions, pins, saved messages and read positions -----------------------


async def test_reactions_pins_saved_messages_and_reading(
    api: Api, world: World, chat: dict, db: AsyncSession
) -> None:
    theirs, public = chat["theirs"]["id"], chat["public"]["id"]
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        reacted = await ok(client, "react_to_message", message_id=theirs, emoji="👍")
        reactions = reacted.data["message"]["reactions"]
        assert [(r["emoji"], r["count"], r["mine"]) for r in reactions] == [("👍", 1, True)]
        await ok(client, "pin_message", message_id=theirs)
        await ok(client, "save_message", message_id=theirs)
        state_before = await db.scalar(
            select(ConversationMember.last_read_seq).where(
                ConversationMember.user_id == world.editor.id,
                ConversationMember.conversation_id == uuid.UUID(public),
            )
        )
        await db.commit()
        read = await ok(client, "mark_conversation_read", conversation_id=public)
        too_long = await call(client, "react_to_message", message_id=theirs, emoji="x" * 65)
        assert (await db.scalar(select(func.count()).select_from(MessageReaction))) == 1
        assert (await db.get_one(Message, uuid.UUID(theirs))).pinned_at is not None
        assert await db.scalar(select(func.count()).select_from(SavedMessage)) == 1
        await db.commit()
        await ok(client, "react_to_message", message_id=theirs, emoji="👍", remove=True)
        await ok(client, "pin_message", message_id=theirs, pinned=False)
        await ok(client, "save_message", message_id=theirs, saved=False)
    assert read.data["unread_count"] == 0
    assert read.data["last_read_seq"] > state_before
    assert too_long.error["code"] == "request.invalid"
    assert await db.scalar(select(func.count()).select_from(MessageReaction)) == 0
    assert (await db.get_one(Message, uuid.UUID(theirs))).pinned_at is None
    assert await db.scalar(select(func.count()).select_from(SavedMessage)) == 0
    tools = [row[0] for row in await mcp_writes(db)]
    assert tools == [
        "react_to_message",
        "pin_message",
        "save_message",
        "mark_conversation_read",
        "react_to_message",
        "pin_message",
        "save_message",
    ]


async def test_an_archived_channel_takes_no_reaction_nor_pin_as_in_the_api(
    api: Api, world: World, chat: dict
) -> None:
    theirs = chat["theirs"]["id"]
    archived = await world.editor.client.post(f"/conversations/{chat['public']['id']}/archive")
    assert archived.status_code == 200, archived.text
    rest, _ = await api.token(world.editor, include_conversations=True)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        reaction = await call(client, "react_to_message", message_id=theirs, emoji="👍")
        pin = await call(client, "pin_message", message_id=theirs)
    assert reaction.error["code"] == "conversation.archived"
    assert pin.error["code"] == "conversation.archived"
    response = await rest.put(f"/messages/{theirs}/reactions/👍")
    assert await rest_code(response) == reaction.error["code"]
    response = await rest.put(f"/messages/{theirs}/pin")
    assert await rest_code(response) == pin.error["code"]


async def test_marking_as_read_needs_a_membership_as_in_the_api(
    api: Api, world: World, chat: dict
) -> None:
    lobby = await create_channel(world.admin, world.general, "lobby", level_rank=0)
    rest, _ = await api.token(world.viewer, include_conversations=True)
    async with connect(await token(api, world.viewer, include_conversations=True)) as client:
        refused = await call(client, "mark_conversation_read", conversation_id=lobby["id"])
    assert refused.error["code"] == "conversation.membership_required"
    response = await rest.post(f"/conversations/{lobby['id']}/read", json={})
    assert await rest_code(response) == refused.error["code"]


# --- Reach -------------------------------------------------------------------


async def test_out_of_reach_answers_like_missing_for_every_tool(
    api: Api, world: World, chat: dict
) -> None:
    """A private channel of others, a channel above the token's level cap and one outside its
    projects: every message tool answers exactly as for a message that does not exist."""
    labs = await api.create_project(world.owner, world.acme, "Labs")
    ops = await create_channel(world.editor, world.general, "ops", level_rank=10)
    above = await post(world.editor, ops, "level ten words")
    tokens = {
        "full": await token(api, world.editor, include_conversations=True),
        "capped": await token(api, world.editor, include_conversations=True, max_level_rank=0),
        "limited": await token(
            api, world.editor, include_conversations=True, project_ids=[labs["id"]]
        ),
    }
    unreachable = {
        "full": [chat["secret"]["id"]],
        "capped": [chat["secret"]["id"], above["id"]],
        "limited": [chat["secret"]["id"], above["id"], chat["theirs"]["id"]],
    }
    for kind, value in tokens.items():
        async with connect(value) as client:
            for name in sorted(READS | WRITES - {"mark_conversation_read"}):
                args = arguments(chat, name)
                missing = await call(client, name, **{**args, "message_id": str(uuid.uuid4())})
                for message_id in unreachable[kind]:
                    refused = await call(client, name, **{**args, "message_id": message_id})
                    assert refused.error == missing.error, (kind, name)
            missing = await call(
                client, "mark_conversation_read", conversation_id=str(uuid.uuid4())
            )
            refused = await call(
                client, "mark_conversation_read", conversation_id=chat["hidden"]["id"]
            )
            assert refused.error == missing.error
    async with SessionLocal() as session:
        assert (await session.get_one(Message, uuid.UUID(above["id"]))).body == "level ten words"


# --- Revocation --------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_token_revoked_while_a_write_waits_writes_nothing(
    api: Api, world: World, chat: dict, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from syna.mcp import conversations as module

    await post(world.viewer, chat["public"], "one more")
    _, created = await api.token(world.editor, include_conversations=True)
    real = module.still_authorized

    async def revoked_meanwhile(call, **kwargs):
        # Revoked while the call waited for the lock of the conversation.
        await revoke(created["id"])
        await real(call, **kwargs)

    monkeypatch.setattr(module, "still_authorized", revoked_meanwhile)
    before = await state(chat["public"]["id"])
    async with connect(created["token"]) as client:
        await client.list_tools()
        result = await call(client, name, **arguments(chat, name))
    assert result.error["code"] == "auth.token_revoked"
    assert await state(chat["public"]["id"]) == before


async def test_no_message_tool_needs_a_browser(
    api: Api, world: World, chat: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even the owner's token never reaches a path that grants or weakens anything."""
    from syna import permissions

    reached: list = []
    guard = permissions.ensure_browser_session

    def recording(principal) -> None:
        reached.append(principal.token_id)
        guard(principal)

    monkeypatch.setattr(permissions, "ensure_browser_session", recording)
    await join(world.owner, chat["public"])
    async with connect(await token(api, world.owner, include_conversations=True)) as client:
        await ok(client, "get_message", message_id=chat["theirs"]["id"])
        for name in sorted(WRITES - {"delete_message", "edit_message"}):
            await ok(client, name, **arguments(chat, name))
    assert reached == []


async def test_a_message_posted_by_an_agent_never_wakes_the_assistant(
    api: Api, world: World, chat: dict, db: AsyncSession
) -> None:
    fake = FakeResponder()
    previous = assistant.register_responder(fake)
    try:
        async with connect(await token(api, world.editor, include_conversations=True)) as client:
            posted = await ok(
                client, "post_message", conversation_id=chat["public"]["id"], text=ASK
            )
        await answer_all(db)
    finally:
        assistant.register_responder(previous)
    assert posted.data["message"]["text"] == ASK
    assert fake.calls == []
    assert await db.scalar(select(func.count()).select_from(AssistantRequest)) == 0
    assert (
        await db.scalar(select(func.count()).where(Message.author_kind == AuthorKind.ASSISTANT))
        == 0
    )
