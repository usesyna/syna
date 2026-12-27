"""Background work of notifications: e-mails, and the sweeper that keeps them going."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, mail
from syna.automations import notices as _automation_notices  # noqa: F401
from syna.claude_code import notifications as _claude_code_notifications  # noqa: F401
from syna.notifications import email, push
from syna.workspaces import end_notices as _end_notices  # noqa: F401
from syna.workspaces import invites


@jobs.task(mail.SEND_TASK)
async def send_mail(
    *, envelope: str, invite_id: str | None = None, token_hash: str | None = None
) -> None:
    """Send one e-mail composed earlier (an invitation)."""
    message = mail.open_envelope(envelope)
    token_hash = token_hash or invites.legacy_email_token_hash(message.text)
    if token_hash is not None:
        await invites.deliver_email(
            message, envelope, token_hash, invite_id=uuid.UUID(invite_id) if invite_id else None
        )
    else:
        await mail.send(message)


@jobs.task(email.EMAIL_TASK)
async def send_notification_email(*, user_id: str, source_type: str, source_id: str) -> None:
    await email.send_email(uuid.UUID(user_id), source_type, uuid.UUID(source_id))


@jobs.task(push.PUSH_TASK, retries=2)
async def send_push(
    *,
    user_id: str,
    notification_ids: list[str],
    subscription_id: str | None = None,
    attempt: int = 0,
) -> None:
    """Push to the devices of a person. A failure never reaches who caused it."""
    device = uuid.UUID(subscription_id) if subscription_id else None
    await push.send_push(uuid.UUID(user_id), notification_ids, device, attempt)


@jobs.sweeper("notifications.sweep_emails")
async def sweep_emails(session: AsyncSession) -> int:
    return await email.sweep(session)
