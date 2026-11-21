"""Background work of notifications: e-mails, and the sweeper that keeps them going."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, mail
from syna.claude_code import notifications as _claude_code_notifications  # noqa: F401
from syna.notifications import email, push


@jobs.task(mail.SEND_TASK)
async def send_mail(*, envelope: str) -> None:
    """Send one e-mail composed earlier (an invitation)."""
    await mail.send_envelope(envelope)


@jobs.task(email.EMAIL_TASK)
async def send_notification_email(*, user_id: str, source_type: str, source_id: str) -> None:
    await email.send_email(uuid.UUID(user_id), source_type, uuid.UUID(source_id))


@jobs.task(push.PUSH_TASK, retries=2)
async def send_push(*, user_id: str, notification_ids: list[str]) -> None:
    """Push to the devices of a person. A failure never reaches who caused it."""
    await push.send_push(uuid.UUID(user_id), notification_ids)


@jobs.sweeper("notifications.sweep_emails")
async def sweep_emails(session: AsyncSession) -> int:
    return await email.sweep(session)
