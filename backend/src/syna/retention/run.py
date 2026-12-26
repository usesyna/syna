"""Deleting the messages whose time is over, every night.

A batch is one short transaction. It holds the workspace while it reads the rule and the
hold again, so a rule that is stopped, or a hold that is turned on, stops the run there. What
a batch deleted is in the audit log with the batch: counts, never content.
"""

import asyncio
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.db import SessionLocal
from syna.messaging.expunge import announce, expunge, removable
from syna.messaging.models import Conversation, Message
from syna.retention import service
from syna.retention.models import MessageRetention
from syna.slack_import.models import whole
from syna.workspaces import hold
from syna.workspaces.models import Workspace

BATCH = 500
# Between two batches, for the people who are writing.
PAUSE_SECONDS = 0.1

Cursor = tuple[datetime, uuid.UUID]


async def workspaces(session: AsyncSession) -> list[uuid.UUID]:
    """The workspaces with something to look at."""
    return list(
        await session.scalars(
            select(MessageRetention.workspace_id)
            .join(Workspace, Workspace.id == MessageRetention.workspace_id)
            .where(
                MessageRetention.days.is_not(None),
                Workspace.trashed_at.is_(None),
                Workspace.id.not_in(hold.held()),
            )
            .distinct()
        )
    )


async def run(workspace_id: uuid.UUID) -> int:
    """Delete what is over in a workspace; returns how many messages went."""
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        conversations = await service.expiring(session, workspace_id, now)
    total = 0
    for conversation_id in conversations:
        cursor: Cursor | None = None
        while True:
            async with SessionLocal() as session:
                removed, cursor = await _batch(session, workspace_id, conversation_id, now, cursor)
                await session.commit()
            total += removed
            if cursor is None:
                break
            await asyncio.sleep(PAUSE_SECONDS)
    return total


async def _batch(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    now: datetime,
    after: Cursor | None,
) -> tuple[int, Cursor | None]:
    """Delete the next messages of a conversation; the cursor is None after the last ones."""
    project_id = await session.scalar(
        select(Conversation.project_id).where(Conversation.id == conversation_id)
    )
    if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
        return 0, None
    if await hold.is_held(session, workspace_id):
        return 0, None
    rule = await service.rule_of(session, conversation_id)
    if rule.days is None or rule.starts_at > now:
        return 0, None
    conversation = await session.scalar(
        select(Conversation).where(Conversation.id == conversation_id).with_for_update()
    )
    if conversation is None:
        return 0, None
    stmt = select(Message.id, Message.created_at).where(
        Message.conversation_id == conversation_id,
        service.expired(rule, now),
        # A placeholder the replies of others hang from goes with the last of them.
        removable(),
    )
    if after is not None:
        stmt = stmt.where(tuple_(Message.created_at, Message.id) > tuple_(*after))
    rows = (await session.execute(stmt.order_by(Message.created_at, Message.id).limit(BATCH))).all()
    if not rows:
        return 0, None
    # Somebody may pin or save one meanwhile: the rows are held, and the rule asked again.
    # The conversation is held first, as everywhere (``messages.share_conversation``).
    ids = [row.id for row in rows]
    await session.execute(
        select(Message.id).where(Message.id.in_(ids)).order_by(Message.id).with_for_update()
    )
    going = await session.scalars(
        select(Message.id).where(Message.id.in_(ids), service.expired(rule, now), removable())
    )
    removed = await expunge(session, conversation, list(going), droppable=whole(Message.import_id))
    if removed.messages:
        await events.emit(
            session,
            "retention.delete",
            workspace_id=workspace_id,
            target_type="conversation",
            target_id=conversation_id,
            metadata={"messages": removed.messages, "files": removed.files, "days": rule.days},
        )
        await announce(session, conversation)
    last = rows[-1]
    return removed.messages, (last.created_at, last.id) if len(rows) == BATCH else None
