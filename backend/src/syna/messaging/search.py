"""Full-text search of messages, limited to the conversations the caller can read; an answer
of the assistant withheld from the caller is never found."""

import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.messaging.access import readable_conversations
from syna.messaging.messages import serialize
from syna.messaging.models import Conversation, Message, MessageAttachment
from syna.messaging.schemas import MessageSearchPage
from syna.permissions import Principal
from syna.storage.models import Attachment


async def search_messages(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID | None,
    *,
    query: str,
    conversation_id: uuid.UUID | None = None,
    conversation_ids: Collection[uuid.UUID] | None = None,
    author_id: uuid.UUID | None = None,
    after: datetime | None = None,
    before: datetime | None = None,
    has_attachment: bool | None = None,
    limit: int = 20,
    offset: int = 0,
    places: dict[uuid.UUID, dict[str, Any]] | None = None,
) -> MessageSearchPage:
    """Messages matching the words of ``query`` (quotes, ``or`` and ``-word`` work), newest
    first. Nothing says how many messages matched in conversations the caller cannot read.

    ``places`` receives where the conversation of each message found was (workspace,
    project, level, audience, privacy), read with its text in one statement."""
    readable = (
        readable_conversations(principal, workspace_id=workspace_id)
        .with_only_columns(Conversation.id)
        .subquery()
    )
    tsquery = func.websearch_to_tsquery("simple", query)
    indexed_match = Message.search.op("@@")(tsquery)
    stmt = (
        select(
            Message,
            Conversation.workspace_id,
            Conversation.project_id,
            Conversation.level_rank,
            Conversation.audience_id,
            Conversation.is_private,
            Conversation.page_id,
            indexed_match.label("indexed_match"),
        )
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.conversation_id.in_(select(readable.c.id)),
            Message.deleted_at.is_(None),
            # Page redaction can change even a negated or phrase match. Include bodies
            # that might contain page links so they can be evaluated after rendering.
            or_(indexed_match, Message.body.op("~")(r"[/<\[]")),
        )
        .order_by(Message.created_at.desc(), Message.id)
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)
    if conversation_ids is not None:
        stmt = stmt.where(Message.conversation_id.in_(conversation_ids))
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
    # Apply the offset and the lookahead only to matches whose sources are readable.
    found = await session.stream(stmt.execution_options(yield_per=limit + 1))
    items = []
    try:
        async for batch in found.partitions():
            rendered = await serialize(session, [row.Message for row in batch], principal)
            changed = {
                message.body
                for row, message in zip(batch, rendered, strict=True)
                if message.body and not message.withheld and message.body != row.Message.body
            }
            matches = set()
            if changed:
                visible = select(
                    func.unnest(cast(sorted(changed), ARRAY(Text))).label("body")
                ).subquery()
                matches = set(
                    await session.scalars(
                        select(visible.c.body).where(
                            func.to_tsvector("simple", visible.c.body).op("@@")(tsquery)
                        )
                    )
                )
            for row, message in zip(batch, rendered, strict=True):
                matches_visible = (
                    row.indexed_match
                    if message.body == row.Message.body
                    else message.body in matches
                )
                if message.withheld or not matches_visible:
                    continue
                if offset:
                    offset -= 1
                    continue
                if len(items) == limit:
                    return MessageSearchPage(items=items, has_more=True)
                items.append(message)
                if places is not None:
                    places[message.conversation_id] = {
                        "workspace_id": row.workspace_id,
                        "project_id": row.project_id,
                        "level_rank": row.level_rank,
                        "audience_id": row.audience_id,
                        "is_private": row.is_private,
                        "page_id": row.page_id,
                    }
    finally:
        await found.close()
    return MessageSearchPage(items=items, has_more=False)
