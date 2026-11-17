"""Keeping the memory in step with conversations, and housekeeping."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.messaging import mirror
from syna.messaging.models import Conversation, Message, MessageAttachment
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
        abandoned = await session.scalars(
            select(MessageAttachment.attachment_id).where(
                MessageAttachment.message_id.is_(None),
                MessageAttachment.created_at < func.now() - UNPOSTED_UPLOAD_LIFETIME,
            )
        )
        await storage.purge_attachments(session, list(abandoned))
        await session.commit()


# Bots and integrations declare their tasks in their own modules.
from syna.messaging import assistant as _assistant  # noqa: E402, F401
from syna.messaging import commands as _commands  # noqa: E402, F401
from syna.messaging import outgoing as _outgoing  # noqa: E402, F401
from syna.messaging import previews as _previews  # noqa: E402, F401
