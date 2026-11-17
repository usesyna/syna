"""Full-text search of messages, limited to the conversations the caller can read; an answer
of the assistant withheld from the caller is never found."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging.access import readable_conversations
from syna.messaging.messages import serialize, withheld
from syna.messaging.models import Conversation, Message, MessageAttachment
from syna.messaging.schemas import MessageSearchPage
from syna.permissions import Principal
from syna.storage.models import Attachment


async def search_messages(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    *,
    query: str,
    conversation_id: uuid.UUID | None = None,
    author_id: uuid.UUID | None = None,
    after: datetime | None = None,
    before: datetime | None = None,
    has_attachment: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> MessageSearchPage:
    """Messages matching the words of ``query`` (quotes, ``or`` and ``-word`` work), newest
    first. Nothing says how many messages matched in conversations the caller cannot read."""
    readable = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .subquery()
    )
    stmt = (
        select(Message)
        .where(
            Message.conversation_id.in_(select(readable.c.id)),
            Message.deleted_at.is_(None),
            Message.search.op("@@")(func.websearch_to_tsquery("simple", query)),
        )
        .order_by(Message.created_at.desc(), Message.id)
        .limit(limit + 1)
        .offset(offset)
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)
    if author_id is not None:
        stmt = stmt.where(Message.author_id == author_id)
    if after is not None:
        stmt = stmt.where(Message.created_at >= after)
    if before is not None:
        stmt = stmt.where(Message.created_at < before)
    if has_attachment is not None:
        attached = (
            select(MessageAttachment.id)
            .join(Attachment, Attachment.id == MessageAttachment.attachment_id)
            .where(MessageAttachment.message_id == Message.id, Attachment.trashed_at.is_(None))
            .exists()
        )
        stmt = stmt.where(attached if has_attachment else ~attached)
    rows = list(await session.scalars(stmt))
    page = rows[:limit]
    # An answer withheld from the caller is not found: matching its words would tell them.
    hidden = await withheld(session, page, principal)
    return MessageSearchPage(
        items=await serialize(session, [row for row in page if row.id not in hidden], principal),
        has_more=len(rows) > limit,
    )
