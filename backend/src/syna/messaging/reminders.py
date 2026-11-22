"""Personal reminders that enter the notification centre when due."""

import uuid
from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.auth.principal import principal_of_user, still_valid
from syna.errors import ApiError
from syna.messaging import messages, notifications
from syna.messaging.access import readable_ids
from syna.messaging.models import Conversation, Message, MessageReminder, NotificationKind
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal

DELIVER_TASK = "messaging.deliver_reminder"


class ReminderTime(BaseModel):
    due_at: AwareDatetime


async def _target(session: AsyncSession, principal: Principal, message_id: uuid.UUID):
    return (
        await session.execute(
            select(Message, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Conversation.id.in_(readable_ids(principal)),
                messages.reminder_visible(principal),
            )
        )
    ).one_or_none()


async def _enqueue(session: AsyncSession, reminder: MessageReminder) -> None:
    await jobs.enqueue(
        session,
        DELIVER_TASK,
        reminder_id=reminder.id,
        delay=max(reminder.due_at - datetime.now(UTC), datetime.resolution),
        idempotency_key=f"reminder:{reminder.id}:{reminder.due_at.timestamp()}",
    )


async def schedule(
    session: AsyncSession, principal: Principal, message_id: uuid.UUID, due_at: datetime
) -> ReminderTime:
    target = await _target(session, principal, message_id)
    if target is None:
        raise ApiError(404, "message.not_found", "Message not found")
    if due_at <= datetime.now(UTC):
        raise ApiError(422, "message_reminder.past", "Choose a time in the future")
    _, conversation = target
    stmt = insert(MessageReminder).values(
        user_id=principal.user_id, message_id=message_id, due_at=due_at
    )
    reminder = await session.scalar(
        stmt.on_conflict_do_update(
            index_elements=[MessageReminder.user_id, MessageReminder.message_id],
            set_={"due_at": stmt.excluded.due_at},
        ).returning(MessageReminder)
    )
    await _enqueue(session, reminder)
    # Personal activity stays out of the workspace audit log.
    await events.emit(
        session,
        "message_reminder.schedule",
        workspace_id=conversation.workspace_id,
        target_type="message_reminder",
        target_id=reminder.id,
        audit=False,
    )
    return ReminderTime(due_at=reminder.due_at)


async def deliver(session: AsyncSession, reminder_id: uuid.UUID) -> None:
    reminder = await session.scalar(
        select(MessageReminder)
        .where(MessageReminder.id == reminder_id, MessageReminder.due_at <= func.clock_timestamp())
        .with_for_update()
    )
    if reminder is None:
        return
    principal = await principal_of_user(session, reminder.user_id, include_active_sessions=True)
    target = (
        await _target(session, principal, reminder.message_id)
        if await still_valid(session, principal)
        else None
    )
    await session.delete(reminder)
    if target is None:
        return
    message, conversation = target
    await notifications.forget_reminder(
        session, conversation.id, message.id, user_id=reminder.user_id
    )
    # The target is independent of the ordinary per-message notification and its read position.
    notice = Notification(
        user_id=reminder.user_id,
        workspace_id=conversation.workspace_id,
        kind=NotificationKind.MESSAGE_REMINDER,
        source_type="conversation",
        source_id=conversation.id,
        conversation_id=conversation.id,
        target_type="message",
        target_id=message.id,
        thread_id=message.thread_root_id,
        emailed_at=datetime.now(UTC),
    )
    session.add(notice)
    await session.flush()
    await registry.publish(session, [notice])


async def sweep(session: AsyncSession) -> int:
    due = list(
        await session.scalars(
            select(MessageReminder)
            .where(MessageReminder.due_at < func.clock_timestamp())
            .order_by(MessageReminder.due_at)
            .limit(500)
        )
    )
    for reminder in due:
        await _enqueue(session, reminder)
    return len(due)
