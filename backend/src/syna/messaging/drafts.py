"""Messages a person started and did not send, kept so that they follow them to every device.

The web app writes a draft in its browser first and then here, under the key it gave it. The
last one written wins, by the time it was written at. A draft that was sent or emptied leaves its
key with nothing in it, so that another device forgets its copy too. Nobody else can read a draft.
"""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.errors import ApiError
from syna.messaging.models import MessageDraft

LIFETIME = timedelta(days=30)
MAX_BYTES = 256 * 1024
MAX_KEPT = 300


def owned_key(key: str, user_id: uuid.UUID) -> bool:
    """Whether a key names a conversation, a thread or a merged thread of this person."""
    return re.fullmatch(rf"(account|thread):{user_id}:[A-Za-z0-9:,._-]{{1,160}}", key) is not None


async def of_person(session: AsyncSession, user_id: uuid.UUID) -> list[MessageDraft]:
    return list(
        await session.scalars(
            select(MessageDraft)
            .where(
                MessageDraft.user_id == user_id,
                MessageDraft.saved_at > datetime.now(UTC) - LIFETIME,
            )
            .order_by(MessageDraft.saved_at.desc())
            .limit(MAX_KEPT)
        )
    )


async def save(
    session: AsyncSession,
    user_id: uuid.UUID,
    key: str,
    content: dict[str, Any] | None,
    saved_at: datetime,
) -> None:
    if not owned_key(key, user_id):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "draft.wrong_key", "This draft is not yours"
        )
    if content is not None and len(json.dumps(content)) > MAX_BYTES:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "draft.too_large",
            "The draft is too large to follow you to other devices",
            params={"max_bytes": MAX_BYTES},
        )
    # A clock that runs ahead must not win for ever.
    written = min(saved_at, datetime.now(UTC))
    upsert = insert(MessageDraft).values(
        user_id=user_id, key=key, content=content, saved_at=written
    )
    await session.execute(
        upsert.on_conflict_do_update(
            index_elements=["user_id", "key"],
            set_={"content": upsert.excluded.content, "saved_at": upsert.excluded.saved_at},
            where=MessageDraft.saved_at <= upsert.excluded.saved_at,
        )
    )
    newest = (
        select(MessageDraft.id)
        .where(MessageDraft.user_id == user_id)
        .order_by(MessageDraft.saved_at.desc())
        .limit(MAX_KEPT)
    )
    await session.execute(
        delete(MessageDraft).where(MessageDraft.user_id == user_id, MessageDraft.id.not_in(newest))
    )


async def prune(session: AsyncSession) -> None:
    await session.execute(delete(MessageDraft).where(MessageDraft.saved_at < func.now() - LIFETIME))
