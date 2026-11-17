"""Housekeeping of messaging."""

from datetime import timedelta

from sqlalchemy import func, select

from syna import jobs
from syna.db import SessionLocal
from syna.messaging.models import MessageAttachment
from syna.storage import service as storage

# How long a file uploaded to a conversation waits for its message.
UNPOSTED_UPLOAD_LIFETIME = timedelta(hours=24)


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
