"""Keeping the memory in step with conversations, and housekeeping."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.messaging import drafts, mirror, reminders, scheduled, unread
from syna.messaging import guests as _guests  # noqa: F401 - registers guest invite checks
from syna.messaging.models import (
    Conversation,
    Message,
    MessageAttachment,
    ScheduledMessage,
    ScheduledState,
)
from syna.storage import service as storage

# How long a file uploaded to a conversation waits for its message.
UNPOSTED_UPLOAD_LIFETIME = timedelta(hours=24)
# A mark is given this long to be followed before the sweeper takes over.
STALE_AFTER = timedelta(minutes=1)
SWEEP_BATCH = 500


@jobs.task(mirror.SYNC_TASK)
async def sync_memory(*, conversation_id: str) -> None:
    """Mirror what changed in a conversation into the memory. Safe to run twice."""
    more = True
    while more:
        async with SessionLocal() as session:
            more = await mirror.sync_step(session, uuid.UUID(conversation_id))
            await session.commit()


@jobs.task(unread.TASK)
async def publish_unread(*, conversation_id: str) -> None:
    """Send the members of a conversation their unread counts after new messages."""
    async with SessionLocal() as session:
        await unread.publish(session, uuid.UUID(conversation_id))
        await session.commit()


@jobs.sweeper("messaging.sweep_memory_sync", cron="* * * * *")
async def sweep_memory_sync(session: AsyncSession) -> int:
    """Enqueue again the conversations still marked after a job should have run."""
    stale = func.now() - STALE_AFTER
    marked = select(Message.conversation_id).where(Message.memory_sync_requested_at < stale)
    rebuilding = select(Conversation.id).where(Conversation.memory_rebuild_requested_at < stale)
    conversation_ids = list(await session.scalars(marked.union(rebuilding).limit(SWEEP_BATCH)))
    for conversation_id in conversation_ids:
        await mirror.enqueue(session, conversation_id, prompt=True)
    return len(conversation_ids)


@jobs.periodic("messaging.purge_unposted_uploads", cron="23 * * * *")
async def purge_unposted_uploads() -> None:
    """Delete the files uploaded for a message that was never posted."""
    async with SessionLocal() as session:
        # Files of a scheduled message wait for it.
        waiting = select(func.unnest(ScheduledMessage.attachment_ids)).where(
            ScheduledMessage.state != ScheduledState.SENT
        )
        abandoned = await session.scalars(
            select(MessageAttachment.attachment_id).where(
                MessageAttachment.message_id.is_(None),
                MessageAttachment.created_at < func.now() - UNPOSTED_UPLOAD_LIFETIME,
                MessageAttachment.attachment_id.not_in(waiting),
            )
        )
        await storage.purge_attachments(session, list(abandoned))
        await session.commit()


@jobs.periodic("messaging.prune_drafts", cron="37 3 * * *")
async def prune_drafts() -> None:
    """Forget the drafts nobody came back to for a month."""
    async with SessionLocal() as session:
        await drafts.prune(session)
        await session.commit()


@jobs.task(scheduled.SEND_TASK)
async def send_scheduled(*, scheduled_id: str) -> None:
    """Post a scheduled message at its time, as its author."""
    await scheduled.send_due(uuid.UUID(scheduled_id))


@jobs.sweeper("messaging.sweep_scheduled", cron="* * * * *")
async def sweep_scheduled(session: AsyncSession) -> int:
    """Enqueue again the scheduled messages that are due and still waiting."""
    return await scheduled.sweep(session)


@jobs.task(reminders.DELIVER_TASK)
async def deliver_reminder(*, reminder_id: str) -> None:
    async with SessionLocal() as session:
        await reminders.deliver(session, uuid.UUID(reminder_id))
        await session.commit()


@jobs.sweeper("messaging.sweep_reminders", cron="* * * * *")
async def sweep_reminders(session: AsyncSession) -> int:
    return await reminders.sweep(session)


# Bots and integrations declare their tasks in their own modules.
from syna.messaging import assistant as _assistant  # noqa: E402, F401
from syna.messaging import commands as _commands  # noqa: E402, F401
from syna.messaging import outgoing as _outgoing  # noqa: E402, F401
from syna.messaging import previews as _previews  # noqa: E402, F401
from syna.messaging import voice as _voice  # noqa: E402, F401
