"""The conversation tools of the MCP server: only for tokens created with the conversations
option, reading what the token's person reads, posting as that person, nothing more."""

import uuid

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.models import PersonalAccessToken
from syna.mcp.server import rate_limit
from syna.messaging import assistant
from syna.messaging.models import Message, ScheduledMessage

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import add_member, create_channel, open_direct, post
from .test_messaging_assistant import ASK, FakeResponder, Result, answer_all

CONVERSATION_READ_TOOLS = {
    "list_calls",
    "list_conversations",
    "read_conversation",
    "read_thread",
    "get_message",
    "search_messages",
    "list_conversation_members",
    "list_mentions",
    "list_my_threads",
    "list_pinned_messages",
    "list_mention_groups",
    "list_conversation_files",
    "list_saved_messages",
    "list_scheduled_messages",
}
CONVERSATION_WRITE_TOOLS = {
    "create_row_from_message",
    "open_row_conversation",
    "forward_message",
    "post_message",
    "edit_message",
    "delete_message",
    "react_to_message",
    "save_mention_group",
    "delete_mention_group",
    "create_poll",
    "vote_in_poll",
    "close_poll",
    "pin_message",
    "save_message",
    "mark_conversation_read",
    "schedule_message",
    "update_scheduled_message",
    "cancel_scheduled_message",
    "create_channel",
    "update_channel",
    "archive_channel",
    "join_channel",
    "leave_channel",
    "open_direct_conversation",
}
CONVERSATION_TOOLS = CONVERSATION_READ_TOOLS | CONVERSATION_WRITE_TOOLS


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


@pytest.fixture
async def spaces(world: World) -> dict[str, dict]:
    """A public channel, a private one with the editor, a private one without, a direct one."""
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    private = await create_channel(
        world.editor, world.general, "core", is_private=True, level_rank=0
    )
    assert (await add_member(world.editor, private, world.viewer)).status_code == 200
    hidden = await create_channel(world.admin, world.general, "board", is_private=True)
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, public, "zephyr rollout starts monday")
    await post(world.editor, private, "zephyr budget is tight")
    await post(world.admin, hidden, "zephyr acquisition talks")
    await post(world.viewer, direct, "zephyr lunch?")
    return {"public": public, "private": private, "hidden": hidden, "direct": direct}


async def test_the_tools_need_the_conversations_option(
    api: Api, world: World, spaces: dict[str, dict]
) -> None:
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert not names & CONVERSATION_TOOLS
        refused = await call(client, "list_conversations")
        assert refused.error["code"] == "tool.not_found"
        refused = await call(client, "read_conversation", conversation_id=spaces["public"]["id"])
        assert refused.error["code"] == "tool.not_found"
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names >= CONVERSATION_TOOLS
    opted = await token(api, world.editor, include_conversations=True, read_only=True)
    async with connect(opted) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names & CONVERSATION_TOOLS == CONVERSATION_READ_TOOLS


async def test_listing_shows_what_the_person_reads(
    api: Api, world: World, spaces: dict[str, dict]
) -> None:
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        listed = await ok(client, "list_conversations")
    ids = {entry["id"] for entry in listed.data["conversations"]}
    assert ids == {spaces[name]["id"] for name in ("public", "private", "direct")}
    assert listed.data["untrusted_content"] is True
    assert "board" not in listed.dump()
    [direct] = [c for c in listed.data["conversations"] if c["id"] == spaces["direct"]["id"]]
    assert {p["name"] for p in direct["participants"]} == {"Editor", "Viewer"}

    # A token limited to some projects never reaches a direct conversation.
    limited = await token(
        api, world.editor, include_conversations=True, project_ids=[world.general]
    )
    async with connect(limited) as client:
        listed = await ok(client, "list_conversations")
    ids = {entry["id"] for entry in listed.data["conversations"]}
    assert ids == {spaces["public"]["id"], spaces["private"]["id"]}


async def test_reading_and_searching_stay_within_reach(
    api: Api, world: World, spaces: dict[str, dict]
) -> None:
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        history = await ok(client, "read_conversation", conversation_id=spaces["private"]["id"])
        [message] = [m for m in history.data["messages"] if m["author"]["kind"] == "person"]
        assert message["text"] == "zephyr budget is tight"
        assert message["author"]["name"] == "Editor"
        assert message["untrusted"] is True
        assert history.text.startswith("[untrusted content]")

        hidden = await call(client, "read_conversation", conversation_id=spaces["hidden"]["id"])
        missing = await call(client, "read_conversation", conversation_id=str(uuid.uuid4()))
        assert hidden.error == missing.error
        assert hidden.error["code"] == "conversation.not_found"

        found = await ok(client, "search_messages", query="zephyr")
        texts = {hit["text"] for hit in found.data["messages"]}
        assert texts == {
            "zephyr rollout starts monday",
            "zephyr budget is tight",
            "zephyr lunch?",
        }
        assert "acquisition" not in found.dump()


async def test_a_thread_reads_like_the_messaging_api(
    api: Api, world: World, spaces: dict[str, dict]
) -> None:
    root = await post(world.editor, spaces["public"], "release notes?")
    reply = await post(world.viewer, spaces["public"], "drafting them", thread_root_id=root["id"])
    hidden_root = await post(world.admin, spaces["hidden"], "offer")
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        thread = await ok(client, "read_thread", message_id=reply["id"])
        assert thread.data["root"]["text"] == "release notes?"
        assert [r["text"] for r in thread.data["replies"]] == ["drafting them"]
        refused = await call(client, "read_thread", message_id=hidden_root["id"])
        missing = await call(client, "read_thread", message_id=str(uuid.uuid4()))
        assert refused.error == missing.error


async def test_posting_writes_as_the_person_and_is_audited(
    api: Api, world: World, spaces: dict[str, dict], db: AsyncSession
) -> None:
    root = await post(world.viewer, spaces["public"], "who owns the rollout?")
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        posted = await ok(
            client,
            "post_message",
            conversation_id=spaces["public"]["id"],
            text="I do",
            thread_root_id=root["id"],
        )
        refused = await call(
            client, "post_message", conversation_id=spaces["hidden"]["id"], text="hello"
        )
        assert refused.error["code"] == "conversation.not_found"
    message = await db.get(Message, uuid.UUID(str(posted.data["message"]["id"])))
    assert message is not None
    assert (message.author_id, message.author_kind.value) == (world.editor.id, "person")
    assert message.thread_root_id == uuid.UUID(root["id"])
    event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "mcp.write"))
    assert event is not None
    assert (event.target_type, event.target_id) == ("conversation", spaces["public"]["id"])
    assert event.details["tool"] == "post_message"
    hidden_messages = await db.scalars(
        select(Message.body).where(Message.conversation_id == uuid.UUID(spaces["hidden"]["id"]))
    )
    assert list(hidden_messages) == ["zephyr acquisition talks"]


async def test_a_token_that_loses_the_option_loses_the_tools_at_the_next_call(
    api: Api, world: World, spaces: dict[str, dict], db: AsyncSession
) -> None:
    public = spaces["public"]["id"]
    opted = await token(api, world.editor, include_conversations=True)
    async with connect(opted) as client:
        refused = await call(
            client,
            "post_message",
            conversation_id=public,
            text="for later",
            send_at="2030-01-01T09:00:00Z",
        )
        # Scheduling is its own tool (schedule_message), re-checked when it is sent.
        assert refused.error["code"] == "request.invalid"
        await ok(client, "post_message", conversation_id=public, text="for now")
    assert await db.scalar(select(func.count()).select_from(ScheduledMessage)) == 0
    await db.execute(update(PersonalAccessToken).values(include_conversations=False))
    await db.commit()
    async with connect(opted) as client:
        refused = await call(client, "post_message", conversation_id=public, text="after")
        assert refused.error["code"] == "tool.not_found"
    bodies = await db.scalars(
        select(Message.body).where(Message.conversation_id == uuid.UUID(public))
    )
    assert sorted(bodies) == ["for now", "zephyr rollout starts monday"]


async def test_the_assistant_and_what_happened_are_listed_as_what_they_are(
    api: Api, world: World, spaces: dict[str, dict], db: AsyncSession
) -> None:
    public = spaces["public"]
    assert (await world.admin.client.post(f"/conversations/{public['id']}/join")).is_success
    fake = FakeResponder()
    fake.result = Result("answered", "On Monday.")
    previous = assistant.register_responder(fake)
    try:
        await post(world.editor, public, ASK)
        await answer_all(db)
    finally:
        assistant.register_responder(previous)

    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        read = await ok(client, "read_conversation", conversation_id=public["id"])
    listed = read.data["messages"]
    kinds = [message["author"]["kind"] for message in listed]
    assert {"person", "system"} <= set(kinds)
    joined = [message for message in listed if message["author"]["kind"] == "system"]
    assert "member.joined" in {message["event"] for message in joined}
    assert all(message["text"] == "" for message in joined)
    assert "system: member.joined" in read.text
    assert all(message["untrusted"] is True for message in listed)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        asked = next(message for message in listed if message["text"] == ASK)
        thread = await ok(client, "read_thread", message_id=asked["id"])
    replies = [m for m in thread.data["replies"] if m["author"]["kind"] == "assistant"]
    assert len(replies) == 1
    assert (replies[0]["author"]["id"], replies[0]["untrusted"]) == (None, True)


async def revoke(token_id: str) -> None:
    """Revoke a token from another transaction, as its owner would meanwhile."""
    from sqlalchemy import delete

    from syna.db import SessionLocal

    async with SessionLocal() as other:
        await other.execute(
            delete(PersonalAccessToken).where(PersonalAccessToken.id == uuid.UUID(token_id))
        )
        await other.commit()


async def test_a_token_revoked_during_a_call_writes_and_reads_nothing(
    api: Api,
    world: World,
    spaces: dict[str, dict],
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from syna.mcp import conversations as tools
    from syna.messaging import messages

    public = spaces["public"]
    _, created = await api.token(world.editor, include_conversations=True)
    found = tools.require_access

    async def revoked_meanwhile(*args, **kwargs):
        access = await found(*args, **kwargs)
        await revoke(created["id"])
        return access

    monkeypatch.setattr(tools, "require_access", revoked_meanwhile)
    async with connect(created["token"]) as client:
        # The client knows the tools before the token goes.
        await client.list_tools()
        posted = await call(client, "post_message", conversation_id=public["id"], text="late")
    assert posted.is_error
    assert posted.error["code"] == "auth.token_revoked"
    count = await db.scalar(select(func.count()).where(Message.body == "late"))
    await db.commit()
    assert count == 0

    monkeypatch.setattr(tools, "require_access", found)
    _, created = await api.token(world.editor, include_conversations=True)
    history = messages.history

    async def read_then_revoked(*args, **kwargs):
        page = await history(*args, **kwargs)
        await revoke(created["id"])
        return page

    monkeypatch.setattr(messages, "history", read_then_revoked)
    async with connect(created["token"]) as client:
        await client.list_tools()
        read = await call(client, "read_conversation", conversation_id=public["id"])
    assert read.is_error
    assert "zephyr" not in read.dump()
