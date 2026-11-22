"""Unread counts sent as they change.

A new message changes the unread counts of every member who has not read up to
it. Sending one event per member per message would multiply a busy channel by its
membership, so the counts are sent by a job one second after the first message of
a burst, once per member and conversation (``read.updated``, the event of
``reads.set_read_position``), and the messages that arrive while it waits share
it. Each event is addressed to one person and delivered only while they can read
the conversation, like any other of their read state.
"""

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, realtime
from syna.messaging.access import to_readers
from syna.messaging.conversations import mention_count, unread_count
from syna.messaging.models import Conversation, ConversationMember
from syna.messaging.schemas import ReadStateOut
from syna.realtime.publishing import order_publication
from syna.workspaces.models import Workspace

TASK = "messaging.publish_unread"
# How long the first message of a burst waits before the counts are sent.
DELAY = timedelta(seconds=1)


async def enqueue(session: AsyncSession, conversation_id: uuid.UUID) -> None:
    """One waiting job per conversation: a burst of messages shares it."""
    await jobs.enqueue(
        session,
        TASK,
        idempotency_key=f"messaging-unread:{conversation_id}",
        delay=DELAY,
        conversation_id=conversation_id,
    )


async def publish(session: AsyncSession, conversation_id: uuid.UUID) -> int:
    """Send each member who has something unread their counts as they are now; returns how
    many were sent. The caller commits.

    Whoever has nothing unread (the author of what is new, someone who read it meanwhile)
    already has the right counts.
    """
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        return 0
    # The events are written in the workspace: a removal of it waits for them, or is
    # waited for here, and then there is nobody left to tell.
    workspace = await session.scalar(
        select(Workspace.id)
        .where(Workspace.id == conversation.workspace_id)
        .with_for_update(read=True, key_share=True)
    )
    if workspace is None:
        return 0
    await order_publication(session)
    rows = (
        await session.execute(
            select(ConversationMember, unread_count(), mention_count())
            .where(
                ConversationMember.conversation_id == conversation.id,
                ConversationMember.last_read_seq
                < select(Conversation.last_seq)
                .where(Conversation.id == conversation_id)
                .scalar_subquery(),
            )
            .order_by(ConversationMember.id)
        )
    ).all()
    rows = [row for row in rows if row[1] or row[2]]
    for member, unread, mentions in rows:
        await realtime.publish(
            session,
            "read.updated",
            ReadStateOut(
                conversation_id=conversation.id,
                last_read_seq=member.last_read_seq,
                unread_count=unread,
                mention_count=mentions,
            ),
            to_readers(conversation, [member.user_id]),
        )
    return len(rows)
