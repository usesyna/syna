"""Housekeeping of messaging."""

from datetime import timedelta

from sqlalchemy import func, select, update

from syna import jobs
from syna.db import SessionLocal
from syna.messaging.models import MessageAttachment
from syna.storage.models import Attachment

# How long a file uploaded to a conversation waits for its message.
UNPOSTED_UPLOAD_LIFETIME = timedelta(hours=24)


@jobs.periodic("messaging.trash_unposted_uploads", cron="23 * * * *")
async def trash_unposted_uploads() -> None:
    """Trash the files uploaded for a message that was never posted."""
    abandoned = select(MessageAttachment.attachment_id).where(
        MessageAttachment.message_id.is_(None),
        MessageAttachment.created_at < func.now() - UNPOSTED_UPLOAD_LIFETIME,
    )
    async with SessionLocal() as session:
        await session.execute(
            update(Attachment)
            .where(Attachment.id.in_(abandoned), Attachment.trashed_at.is_(None))
            .values(trashed_at=func.now())
        )
        await session.commit()
