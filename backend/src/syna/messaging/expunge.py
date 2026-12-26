"""Taking many messages out for good at once: those that expire (``syna.retention``) and those
of an import that is removed (``syna.slack_import``).

A message goes with everything made of it that shows its text: its history, reactions, files,
notifications, saved and reminder entries, the quotes of it in other conversations, its place
in the memory with the facts nobody verified, the answers kept from it. The rows and pages
somebody made from it are theirs and stay.

The row itself is deleted. It stays as a placeholder without content only while something
hangs from it: the replies of its thread that are not going, one somebody wrote to be sent
later, or the answer of the assistant to it. The placeholder goes with the last of them.

One event (``message.expunge``) says it to the other domains; the caller tells the clients.
"""

import contextlib
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import (
    ColumnElement,
    and_,
    delete,
    exists,
    false,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, realtime
from syna.audiences import service as audiences
from syna.memory import service as memory
from syna.messaging import conversations, messages, mirror
from syna.messaging.access import readers_now
from syna.messaging.integration_models import AssistantRequest
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    Message,
    MessageAttachment,
    MessageReaction,
    MessageReminder,
    MessageRevision,
    MessageRow,
    MessageVote,
    Notification,
    NotificationKind,
    SavedMessage,
    ScheduledMessage,
    ScheduledState,
)
from syna.storage import service as storage
from syna.storage.models import Attachment


@dataclass(frozen=True, slots=True)
class Expunged:
    messages: int = 0
    files: int = 0

    def __add__(self, other: "Expunged") -> "Expunged":
        return Expunged(self.messages + other.messages, self.files + other.files)


async def expunge(
    session: AsyncSession,
    conversation: Conversation,
    message_ids: Collection[uuid.UUID],
    *,
    droppable: ColumnElement[bool],
) -> Expunged:
    """Remove these messages of a conversation the caller has locked for update. With the
    last reply of a thread goes the placeholder it hung from, when it is ``droppable``."""
    going = {
        row.id: row
        for row in await session.execute(
            select(
                Message.id,
                Message.thread_root_id,
                Message.created_at,
                Message.deleted_at,
                Message.reply_count,
            )
            .where(Message.conversation_id == conversation.id, Message.id.in_(message_ids))
            .with_for_update()
        )
    }
    if not going:
        return Expunged()
    ids = list(going)
    root_ids = {row.thread_root_id or row.id for row in going.values()}
    # The item of a day holds the messages without replies, and one that just got its first
    # reply until the memory follows. A reply is in the item of its thread alone.
    catching_up = set(
        await session.scalars(
            select(func.coalesce(Message.thread_root_id, Message.id)).where(
                Message.memory_sync_requested_at.is_not(None),
                or_(Message.id.in_(root_ids), Message.thread_root_id.in_(root_ids)),
            )
        )
    )
    days = {
        row.created_at.astimezone(UTC).date()
        for row in going.values()
        if row.thread_root_id is None and (row.reply_count == 0 or row.id in catching_up)
    }
    files = await _remove_copies(session, conversation, ids, root_ids, days)

    placeholders = set(
        await session.scalars(
            select(Message.thread_root_id).where(
                Message.thread_root_id.in_(ids), Message.id.not_in(ids)
            )
        )
    ) | set(
        await session.scalars(
            select(AssistantRequest.message_id).where(
                AssistantRequest.message_id.in_(ids),
                AssistantRequest.reply_id.is_not(None),
                AssistantRequest.reply_id.not_in(ids),
            )
        )
    )
    placeholders |= set(
        await session.scalars(
            select(ScheduledMessage.thread_root_id).where(
                ScheduledMessage.thread_root_id.in_(ids), unsent()
            )
        )
    )
    if placeholders:
        await _blank(session, placeholders)
    await session.execute(
        delete(Message)
        .where(Message.id.in_(set(ids) - placeholders))
        .execution_options(synchronize_session=False)
    )
    await _count_replies(session, root_ids, droppable)
    await _mark_survivors(session, conversation, root_ids, days)
    # Told as sources that are gone: the pages and answers written from them follow.
    await events.emit(
        session,
        "message.expunge",
        workspace_id=conversation.workspace_id,
        target_type="message",
        payload={"source_ids": ids},
        audit=False,
    )
    return Expunged(sum(row.deleted_at is None for row in going.values()), files)


def unsent():
    """The messages somebody wrote and that are not posted yet: they are theirs."""
    return ScheduledMessage.state != ScheduledState.SENT


def _needed():
    """Whether something hangs from a message that is only a placeholder."""
    reply = aliased(Message)
    return or_(
        exists().where(reply.thread_root_id == Message.id, reply.deleted_at.is_(None)),
        exists().where(
            AssistantRequest.message_id == Message.id, AssistantRequest.reply_id.is_not(None)
        ),
        exists().where(ScheduledMessage.thread_root_id == Message.id, unsent()),
    )


def removable():
    """The condition of what :func:`expunge` has something to do for."""
    return or_(Message.deleted_at.is_(None), ~_needed())


async def announce(session: AsyncSession, conversation: Conversation) -> None:
    """Have the open clients read the conversation again."""
    await realtime.publish(
        session,
        "messages.removed",
        {"conversation_id": conversation.id},
        conversations.recipients(conversation),
    )


async def _remove_copies(
    session: AsyncSession,
    conversation: Conversation,
    ids: list[uuid.UUID],
    root_ids: set[uuid.UUID],
    days: set[date],
) -> int:
    """What holds the text of the messages elsewhere; returns how many files went."""
    files = list(
        await session.scalars(
            select(MessageAttachment.attachment_id).where(MessageAttachment.message_id.in_(ids))
        )
    )
    await storage.purge_attachments(session, files)
    await messages.forget_quotes(session, ids)
    await session.execute(
        delete(Notification).where(
            Notification.source_id == conversation.id,
            Notification.kind == NotificationKind.MESSAGE_REMINDER,
            Notification.target_type == "message",
            Notification.target_id.in_(ids),
        )
    )
    await realtime.forget(session, *(f"message:{message_id}" for message_id in ids))
    await memory.purge_source_items(
        session,
        connection_id=conversation.id,
        external_ids={
            *(f"thread:{root_id}" for root_id in root_ids),
            *(f"day:{day}" for day in days),
        },
        reason="source_withdrawn",
    )
    return len(files)


async def _blank(session: AsyncSession, message_ids: set[uuid.UUID]) -> None:
    for table in (
        MessageRevision,
        MessageReaction,
        MessageVote,
        MessageReminder,
        MessageRow,
        MessageAttachment,
        Notification,
        SavedMessage,
    ):
        await session.execute(delete(table).where(table.message_id.in_(message_ids)))
    await session.execute(
        update(Message)
        .where(Message.id.in_(message_ids))
        .values(
            deleted_at=func.coalesce(Message.deleted_at, func.now()),
            body="",
            mentions=[],
            link_previews=[],
            integration=None,
            system_event=None,
            forwarded=None,
            forwarded_from_id=None,
            poll=None,
            buttons=None,
            pinned_at=None,
            pinned_by_id=None,
            memory_sync_requested_at=None,
        )
        .execution_options(synchronize_session=False)
    )


async def _count_replies(
    session: AsyncSession, root_ids: set[uuid.UUID], droppable: ColumnElement[bool]
) -> None:
    """Bring the first messages of these threads up to date, and drop the placeholders
    nothing hangs from any more."""
    await session.flush()
    await count_replies(session, Message.id.in_(root_ids))
    await session.execute(
        delete(Message)
        .where(Message.id.in_(root_ids), Message.deleted_at.is_not(None), ~_needed(), droppable)
        .execution_options(synchronize_session=False)
    )


async def count_replies(session: AsyncSession, *roots) -> None:
    """Write what the first messages of threads keep of their replies, from the replies."""
    reply = aliased(Message)
    counted = (
        select(
            reply.thread_root_id.label("root_id"),
            func.count().label("replies"),
            func.max(reply.created_at).label("last"),
            func.array_agg(reply.author_id.distinct())
            .filter(reply.author_id.is_not(None))
            .label("people"),
        )
        .where(
            reply.thread_root_id.in_(select(Message.id).where(*roots)), reply.deleted_at.is_(None)
        )
        .group_by(reply.thread_root_id)
        .cte("counted")
    )
    await session.execute(
        update(Message)
        .where(Message.id == counted.c.root_id)
        .values(
            reply_count=counted.c.replies,
            last_reply_at=counted.c.last,
            reply_user_ids=func.coalesce(
                counted.c.people, literal([], Message.reply_user_ids.type)
            ),
        )
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Message)
        .where(
            *roots,
            Message.reply_count > 0,
            ~exists().where(reply.thread_root_id == Message.id, reply.deleted_at.is_(None)),
        )
        .values(reply_count=0, last_reply_at=None, reply_user_ids=[])
        .execution_options(synchronize_session=False)
    )


async def _mark_survivors(
    session: AsyncSession,
    conversation: Conversation,
    root_ids: set[uuid.UUID],
    days: set[date],
) -> None:
    """The items of the memory that held what is gone are written again with what stays. The
    first message of a thread without replies left goes back to its day."""
    of_the_days = false()
    if days:
        of_the_days = and_(
            Message.thread_root_id.is_(None),
            Message.created_at >= datetime.combine(min(days), time(), UTC),
            Message.created_at < datetime.combine(max(days), time(), UTC) + timedelta(days=1),
            func.date(func.timezone("UTC", Message.created_at)).in_(days),
        )
    marked = await session.execute(
        update(Message)
        .where(
            Message.conversation_id == conversation.id,
            Message.deleted_at.is_(None),
            Message.author_kind != AuthorKind.SYSTEM,
            or_(
                Message.id.in_(root_ids),
                Message.thread_root_id.in_(root_ids),
                of_the_days,
            ),
        )
        .values(memory_sync_requested_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if marked.rowcount:
        await mirror.enqueue(session, conversation.id, prompt=True)


async def delete_conversation(session: AsyncSession, conversation: Conversation) -> None:
    """Delete a conversation nobody wrote in, with its members, its files and what it has in
    the memory; the caller has locked it. Its readers are told to read their access again."""
    readers = await readers_now(session, conversation)
    files = await session.scalars(
        select(MessageAttachment.attachment_id)
        .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
        .where(MessageAttachment.conversation_id == conversation.id)
    )
    await storage.purge_attachments(session, list(files))
    await memory.purge_connection_items(session, conversation.id)
    await conversations.emit_deleted(session, conversation)
    workspace_id, audience_id = conversation.workspace_id, conversation.audience_id
    await session.execute(
        delete(Conversation)
        .where(Conversation.id == conversation.id)
        .execution_options(synchronize_session=False)
    )
    session.expunge(conversation)
    if audience_id is not None:
        # A verified fact drawn from it stays, for the same people.
        with contextlib.suppress(HTTPException):
            await audiences.delete_audience(session, audience_id)
    if readers:
        await realtime.publish(
            session,
            "access.changed",
            {"workspace_id": workspace_id},
            realtime.to_users(sorted(readers), workspace_id=workspace_id),
        )
