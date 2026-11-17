"""Scheduled messages through the MCP server: written now, posted later as the token's person,
and only while the token that scheduled them still works when the time comes."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.mcp.server import rate_limit
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import AuthorKind, Message, ScheduledMessage

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, history, post
from .test_mcp_conversations import revoke, token
from .test_messaging_assistant import ASK
from .test_scheduled_messages import run_due, schedule

READS = {"list_scheduled_messages"}
WRITES = {"schedule_message", "update_scheduled_message", "cancel_scheduled_message"}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


def later(minutes: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


@pytest.fixture
async def rooms(world: World) -> dict:
    public = await create_channel(world.editor, world.general, "launch", level_rank=0)
    hidden = await create_channel(world.admin, world.general, "zeta-council", is_private=True)
    return {"public": public, "hidden": hidden}


async def test_the_tools_need_the_option_and_writes_a_read_write_token(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert not names & (READS | WRITES)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} >= READS | WRITES
    reader = await token(api, world.editor, include_conversations=True, read_only=True)
    async with connect(reader) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names & (READS | WRITES) == READS


async def test_schedule_change_list_cancel_and_the_send_as_the_person(
    api: Api, world: World, rooms: dict, db: AsyncSession
) -> None:
    public = rooms["public"]["id"]
    root = await post(world.viewer, rooms["public"], "who presents?")
    _, created = await api.token(world.editor, include_conversations=True)
    async with connect(created["token"]) as client:
        first = await ok(
            client, "schedule_message", conversation_id=public, text="draft", send_at=later()
        )
        reply = await ok(
            client,
            "schedule_message",
            conversation_id=public,
            text="I do",
            send_at=later(),
            thread_root_id=root["id"],
        )
        dropped = await ok(
            client, "schedule_message", conversation_id=public, text="never", send_at=later()
        )
        scheduled_id = first.data["scheduled_message"]["id"]
        changed = await ok(
            client,
            "update_scheduled_message",
            scheduled_id=scheduled_id,
            text=ASK,
            send_at=later(60),
        )
        await ok(
            client,
            "cancel_scheduled_message",
            scheduled_id=dropped.data["scheduled_message"]["id"],
        )
        listed = await ok(client, "list_scheduled_messages", conversation_id=public)
        empty = await call(client, "update_scheduled_message", scheduled_id=scheduled_id)

    assert changed.data["scheduled_message"]["text"] == ASK
    assert {entry["text"] for entry in listed.data["scheduled_messages"]} == {ASK, "I do"}
    assert all(entry["untrusted"] is True for entry in listed.data["scheduled_messages"])
    assert empty.error["code"] == "request.invalid"
    # Private to the person until sent, then posted as them, with the token's access.
    assert [m["body"] for m in (await history(world.viewer, rooms["public"]))["items"]] == [
        "who presents?"
    ]
    row = await db.get_one(ScheduledMessage, uuid.UUID(scheduled_id))
    assert row.token_id == uuid.UUID(created["id"])
    await db.commit()
    await run_due(db, scheduled_id)
    await run_due(db, reply.data["scheduled_message"]["id"])
    sent = await db.scalar(select(Message).where(Message.body == ASK))
    assert sent is not None
    assert (sent.author_id, sent.author_kind) == (world.editor.id, AuthorKind.PERSON)
    threaded = await db.scalar(select(Message).where(Message.body == "I do"))
    assert threaded is not None
    assert threaded.thread_root_id == uuid.UUID(root["id"])
    # Sent with a token: the mention of the assistant stays text.
    assert await db.scalar(select(func.count()).select_from(AssistantRequest)) == 0
    tools = [
        row[0]
        for row in await db.execute(
            select(AuditEvent.details["tool"].astext)
            .where(AuditEvent.action == "mcp.write")
            .order_by(AuditEvent.created_at)
        )
    ]
    assert tools == [
        "schedule_message",
        "schedule_message",
        "schedule_message",
        "update_scheduled_message",
        "cancel_scheduled_message",
    ]


async def _strip_option(token_id: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == uuid.UUID(token_id))
            .values(include_conversations=False)
        )
        await session.commit()


async def _expire(token_id: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == uuid.UUID(token_id))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()


async def _make_read_only(token_id: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == uuid.UUID(token_id))
            .values(read_only=True)
        )
        await session.commit()


async def _delete(token_id: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            delete(PersonalAccessToken).where(PersonalAccessToken.id == uuid.UUID(token_id))
        )
        await session.commit()


@pytest.mark.parametrize(
    "change", [_delete, _expire, _strip_option, _make_read_only], ids=lambda f: f.__name__
)
async def test_a_token_that_stopped_working_before_the_time_sends_nothing(
    api: Api, world: World, rooms: dict, db: AsyncSession, change
) -> None:
    revoked_by_owner = change is _delete
    _, created = await api.token(world.editor, include_conversations=True)
    async with connect(created["token"]) as client:
        item = await ok(
            client,
            "schedule_message",
            conversation_id=rooms["public"]["id"],
            text="from the agent",
            send_at=later(),
        )
    if revoked_by_owner:
        revoked = await world.editor.client.delete(f"/auth/tokens/{created['id']}")
        assert revoked.status_code == 204
    else:
        await change(created["id"])
    scheduled_id = item.data["scheduled_message"]["id"]
    await run_due(db, scheduled_id)
    failed = (await world.editor.client.get(f"/scheduled-messages/{scheduled_id}")).json()
    assert (failed["state"], failed["failure"]) == ("failed", "no_access")
    assert await db.scalar(select(func.count()).where(Message.body == "from the agent")) == 0


async def test_refusals_are_those_of_the_api(
    api: Api, world: World, rooms: dict, db: AsyncSession
) -> None:
    public, hidden = rooms["public"]["id"], rooms["hidden"]["id"]
    theirs = await schedule(world.viewer, rooms["public"], "the viewer's")
    rest, _ = await api.token(world.editor, include_conversations=True)
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        too_soon = await call(
            client, "schedule_message", conversation_id=public, text="x", send_at=past
        )
        no_zone = await call(
            client,
            "schedule_message",
            conversation_id=public,
            text="x",
            send_at="2030-01-01T09:00:00",
        )
        out_of_reach = await call(
            client, "schedule_message", conversation_id=hidden, text="x", send_at=later()
        )
        missing = await call(
            client,
            "schedule_message",
            conversation_id=str(uuid.uuid4()),
            text="x",
            send_at=later(),
        )
        not_mine = await call(client, "cancel_scheduled_message", scheduled_id=theirs["id"])
        unknown = await call(client, "cancel_scheduled_message", scheduled_id=str(uuid.uuid4()))
        hidden_list = await call(client, "list_scheduled_messages", conversation_id=hidden)
        mine = await ok(
            client, "schedule_message", conversation_id=public, text="soon", send_at=later()
        )
        await run_due(db, mine.data["scheduled_message"]["id"])
        already = await call(
            client, "cancel_scheduled_message", scheduled_id=mine.data["scheduled_message"]["id"]
        )
    assert too_soon.error["code"] == "scheduled_message.invalid_time"
    response = await rest.post(
        f"/conversations/{public}/scheduled-messages", json={"body": "x", "send_at": past}
    )
    assert response.json()["code"] == too_soon.error["code"]
    assert no_zone.error["code"] == "request.invalid"
    assert out_of_reach.error == missing.error
    assert out_of_reach.error["code"] == "conversation.not_found"
    assert not_mine.error == unknown.error
    assert not_mine.error["code"] == "scheduled_message.not_found"
    assert hidden_list.error["code"] == "conversation.not_found"
    assert already.error["code"] == "scheduled_message.already_sent"
    response = await rest.delete(f"/scheduled-messages/{mine.data['scheduled_message']['id']}")
    assert response.json()["code"] == already.error["code"]
    # The viewer's scheduled message is untouched and its text never shown.
    assert (await db.get_one(ScheduledMessage, uuid.UUID(theirs["id"]))).body == "the viewer's"


async def test_a_capped_or_limited_token_reaches_only_its_conversations(
    api: Api, world: World, rooms: dict
) -> None:
    ops = await create_channel(world.editor, world.general, "ops", level_rank=10)
    item = await schedule(world.editor, ops, "level ten plan")
    capped = await token(api, world.editor, include_conversations=True, max_level_rank=0)
    async with connect(capped) as client:
        listed = await ok(client, "list_scheduled_messages")
        refused = await call(
            client, "schedule_message", conversation_id=ops["id"], text="x", send_at=later()
        )
        cancel = await call(client, "cancel_scheduled_message", scheduled_id=item["id"])
    assert "level ten plan" not in listed.dump()
    assert refused.error["code"] == "conversation.not_found"
    assert cancel.error["code"] == "scheduled_message.not_found"


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_token_revoked_while_a_write_waits_writes_nothing(
    api: Api, world: World, rooms: dict, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from syna.mcp import conversations as module

    public = rooms["public"]["id"]
    existing = await schedule(world.editor, rooms["public"], "kept")
    _, created = await api.token(world.editor, include_conversations=True)
    real = module.still_authorized

    async def revoked_meanwhile(call, **kwargs):
        await revoke(created["id"])
        await real(call, **kwargs)

    monkeypatch.setattr(module, "still_authorized", revoked_meanwhile)
    arguments = {
        "schedule_message": {"conversation_id": public, "text": "late", "send_at": later()},
        "update_scheduled_message": {"scheduled_id": existing["id"], "text": "changed"},
        "cancel_scheduled_message": {"scheduled_id": existing["id"]},
    }[name]
    async with connect(created["token"]) as client:
        await client.list_tools()
        result = await call(client, name, **arguments)
    assert result.error["code"] == "auth.token_revoked"
    async with SessionLocal() as session:
        rows = (
            await session.execute(select(ScheduledMessage.body, ScheduledMessage.token_id))
        ).all()
        audited = await session.scalar(select(func.count()).where(AuditEvent.action == "mcp.write"))
    assert [tuple(row) for row in rows] == [("kept", None)]
    assert audited == 0
