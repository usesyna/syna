"""Background work of notifications: e-mails, and the sweeper that keeps them going."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, mail
from syna.notifications import email


@jobs.task(mail.SEND_TASK)
async def send_mail(*, envelope: str) -> None:
    """Send one e-mail composed earlier (an invitation)."""
    await mail.send_envelope(envelope)


@jobs.task(email.EMAIL_TASK)
async def send_notification_email(*, user_id: str, source_type: str, source_id: str) -> None:
    await email.send_email(uuid.UUID(user_id), source_type, uuid.UUID(source_id))


@jobs.sweeper("notifications.sweep_emails")
async def sweep_emails(session: AsyncSession) -> int:
    return await email.sweep(session)
