"""Read positions, unread counts and the in-app notifications list.

Notifications are created with the messages (``syna.messaging.notifications``).
The list is read through the conversations the person can read now: an entry
about a conversation they lost is simply absent, and is not counted.
"""

import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.errors import ApiError
from syna.messaging import conversations
from syna.messaging.access import ConversationAccess, to_readers
from syna.messaging.conversations import IN_TIMELINE
from syna.messaging.messages import serialize
from syna.messaging.models import (
    Conversation,
    ConversationMember,
    Message,
    Notification,
    NotificationKind,
)
from syna.messaging.schemas import MessageOut, NotificationOut, NotificationPage, ReadStateOut
from syna.notifications import service
from syna.permissions import Principal
from syna.realtime.publishing import order_publication


def _notification_not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND, "messaging.notification_not_found", "Notification not found"
    )


# --- Read state -------------------------------------------------------------


async def read_state(session: AsyncSession, member: ConversationMember) -> ReadStateOut:
    unread, mentions = await conversations.counts(session, member)
    return ReadStateOut(
        conversation_id=member.conversation_id,
        last_read_seq=member.last_read_seq,
        unread_count=unread,
        mention_count=mentions,
    )


async def _seq_of(session: AsyncSession, conversation: Conversation, message_id: uuid.UUID) -> int:
    seq = await session.scalar(
        select(Message.seq).where(
            Message.id == message_id, Message.conversation_id == conversation.id
        )
    )
    if seq is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "message.not_found", "Message not found")
    return seq


def _notifications_between(
    member: ConversationMember, *, after_seq: int | None = None, up_to_seq: int | None = None
):
    """The caller's notifications about timeline messages of a part of the conversation."""
    messages = select(Message.id).where(
        Message.conversation_id == member.conversation_id, IN_TIMELINE
    )
    if after_seq is not None:
        messages = messages.where(Message.seq > after_seq)
    if up_to_seq is not None:
        messages = messages.where(Message.seq <= up_to_seq)
    return (
        Notification.user_id == member.user_id,
        Notification.conversation_id == member.conversation_id,
        Notification.message_id.in_(messages),
    )


async def set_read_position(
    session: AsyncSession,
    access: ConversationAccess,
    *,
    read_up_to: uuid.UUID | None = None,
    unread_from: uuid.UUID | None = None,
    observed_seq: int | None = None,
    announce: bool = True,
) -> ReadStateOut:
    """Move the caller's read position: up to a message (the newest by default), or back
    to just before one. The notifications about the messages crossed follow."""
    member = conversations.require_member(access)
    conversation = access.conversation
    if unread_from is not None:
        seq = await _seq_of(session, conversation, unread_from) - 1
        change = (
            update(Notification)
            .where(*_notifications_between(member, after_seq=seq))
            .values(read_at=None)
        )
    else:
        seq = conversation.last_seq
        if observed_seq is not None:
            seq = max(member.last_read_seq, min(observed_seq, seq))
        if read_up_to is not None:
            seq = await _seq_of(session, conversation, read_up_to)
        change = (
            update(Notification)
            .where(*_notifications_between(member, up_to_seq=seq), Notification.read_at.is_(None))
            .values(read_at=func.now())
        )
    member.last_read_seq = seq
    await session.flush()
    await session.execute(change)
    if unread_from is None:
        # Opening the conversation also reads the notifications about it (being added).
        await session.execute(
            update(Notification)
            .where(
                Notification.user_id == member.user_id,
                Notification.target_type == "conversation",
                Notification.target_id == conversation.id,
                Notification.read_at.is_(None),
            )
            .values(read_at=func.now())
        )
    await order_publication(session)
    state = await read_state(session, member)
    if announce:
        await publish_read_position(session, access, state)
    return state


async def publish_read_position(
    session: AsyncSession, access: ConversationAccess, state: ReadStateOut
) -> None:
    await realtime.publish(
        session, "read.updated", state, to_readers(access.conversation, [access.user_id])
    )


# --- The notifications list (deprecated) ------------------------------------
#
# The first list of messaging, kept while the web app moves to the notification
# centre: a view of the same store (``syna.notifications``) through the same
# rules, limited to the notifications about messages.


def _readable(principal: Principal, workspace_id: uuid.UUID | None):
    """Condition: the notification is about a message of a conversation the caller may read
    now, by the rules of the notification centre."""
    [readable] = service.visible(principal, workspace_id, only="conversation")
    return (readable, Notification.message_id.is_not(None))


async def list_notifications(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None,
    unread_only: bool,
    before: uuid.UUID | None,
    limit: int,
) -> NotificationPage:
    """The caller's notifications, newest first, with the message each one is about."""
    mine = _readable(principal, workspace_id)
    stmt = (
        select(Notification, Message)
        .join(Message, Message.id == Notification.message_id)
        .where(*mine)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit + 1)
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    if before is not None:
        cursor = (
            await session.execute(
                select(Notification.created_at, Notification.id).where(
                    Notification.id == before, Notification.user_id == principal.user_id
                )
            )
        ).one_or_none()
        if cursor is None:
            raise _notification_not_found()
        stmt = stmt.where(
            tuple_(Notification.created_at, Notification.id) < tuple_(cursor[0], cursor[1])
        )
    rows = (await session.execute(stmt)).all()
    messages = await serialize(session, [row[1] for row in rows[:limit]], principal)
    unread = await session.scalar(
        select(func.count()).select_from(Notification).where(*mine, Notification.read_at.is_(None))
    )
    return NotificationPage(
        items=[
            notification_out(row[0], message)
            for row, message in zip(rows[:limit], messages, strict=True)
        ],
        has_more=len(rows) > limit,
        unread_count=unread or 0,
    )


def notification_out(
    notification: Notification, message: MessageOut | None = None
) -> NotificationOut:
    return NotificationOut(
        id=notification.id,
        workspace_id=notification.workspace_id,
        kind=notification.kind,
        conversation_id=notification.conversation_id,
        message_id=notification.message_id,
        actor_id=notification.actor_id,
        created_at=notification.created_at,
        read_at=notification.read_at,
        message=message,
    )


async def set_notification_read(
    session: AsyncSession, principal: Principal, notification_id: uuid.UUID, read: bool
) -> NotificationOut:
    notification = await session.scalar(
        select(Notification).where(Notification.id == notification_id, *_readable(principal, None))
    )
    if notification is None:
        raise _notification_not_found()
    if (notification.read_at is not None) != read:
        notification.read_at = datetime.now(UTC) if read else None
        await session.flush()
        await service.publish_read(session, principal.user_id, [notification])
    return notification_out(notification)


async def mark_notifications_read(
    session: AsyncSession,
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    thread_root_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
) -> int:
    """Mark as read the caller's unread notifications of conversations matching the
    filters; all of them without any (``POST /notifications/read`` limited to messaging)."""
    return await service.mark_read(
        session,
        principal,
        Notification.kind != NotificationKind.MESSAGE_REMINDER,
        workspace_id=workspace_id,
        source_type="conversation",
        source_id=conversation_id,
        thread_id=thread_root_id,
        target_id=message_id,
    )
