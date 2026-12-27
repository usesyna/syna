"""Blocking and what it stops."""

import uuid
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from fastapi import status
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User, UserKind
from syna.blocks.models import UserBlock
from syna.errors import ApiError
from syna.notifications.models import Notification

if TYPE_CHECKING:
    from syna.messaging.models import Conversation

#: What a person does to reach another. Work and access are not among them: an assigned task,
#: a form that was answered or a request to open something still arrive.
SOCIAL = frozenset(
    {
        "mention",
        "direct_message",
        "thread_reply",
        "keyword",
        "message",
        "conversation_added",
        "comment_mention",
        "comment_reply",
        "comment_thread_opened",
        "comment_thread_resolved",
    }
)


async def list_blocked(
    session: AsyncSession, user_id: uuid.UUID
) -> Sequence[tuple[User, datetime]]:
    return (
        await session.execute(
            select(User, UserBlock.created_at)
            .join(UserBlock, UserBlock.blocked_id == User.id)
            .where(UserBlock.blocker_id == user_id)
            .order_by(func.lower(User.name), User.id)
        )
    ).all()


async def block(session: AsyncSession, user_id: uuid.UUID, other_id: uuid.UUID) -> None:
    """Block a person the caller knows of (checked by the route). What of theirs was waiting
    to be read counts as read, and is not sent any more."""
    if other_id == user_id:
        raise ApiError(status.HTTP_409_CONFLICT, "block.yourself", "You cannot block yourself")
    await session.execute(
        insert(UserBlock).values(blocker_id=user_id, blocked_id=other_id).on_conflict_do_nothing()
    )
    await session.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.actor_id == other_id,
            Notification.kind.in_(SOCIAL),
            Notification.read_at.is_(None),
        )
        .values(read_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def unblock(session: AsyncSession, user_id: uuid.UUID, other_id: uuid.UUID) -> None:
    await session.execute(
        delete(UserBlock).where(UserBlock.blocker_id == user_id, UserBlock.blocked_id == other_id)
    )


async def who_blocked(
    session: AsyncSession, person_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Those among ``user_ids`` who blocked the person."""
    return set(
        await session.scalars(
            select(UserBlock.blocker_id).where(
                UserBlock.blocked_id == person_id, UserBlock.blocker_id.in_(user_ids)
            )
        )
    )


async def ensure_reaches(
    session: AsyncSession, sender_id: uuid.UUID, participant_ids: Collection[uuid.UUID]
) -> None:
    """Refuse what one person sends to another when either blocked the other. Who was blocked
    is told that it cannot be delivered, not why."""
    others = set(participant_ids) - {sender_id}
    if len(others) != 1:
        return
    [other_id] = others
    blockers = set(
        await session.scalars(
            select(UserBlock.blocker_id).where(
                or_(
                    and_(UserBlock.blocker_id == other_id, UserBlock.blocked_id == sender_id),
                    and_(UserBlock.blocker_id == sender_id, UserBlock.blocked_id == other_id),
                )
            )
        )
    )
    if sender_id in blockers:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "block.unblock_first",
            "You blocked this person: unblock them to write to them",
        )
    if blockers:
        raise ApiError(
            status.HTTP_409_CONFLICT, "message.not_delivered", "This message cannot be delivered"
        )


async def ensure_delivered(
    session: AsyncSession, conversation: "Conversation", sender_id: uuid.UUID | None
) -> None:
    """:func:`ensure_reaches` for what is sent in a conversation: only one between two people
    is written to someone."""
    if conversation.kind == "direct" and sender_id is not None:
        await ensure_reaches(session, sender_id, conversation.participant_ids or [])


async def is_person(session: AsyncSession, user_id: uuid.UUID) -> bool:
    found = select(User.id).where(User.id == user_id, User.kind == UserKind.PERSON)
    return await session.scalar(found) is not None
