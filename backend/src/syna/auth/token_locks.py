"""Coordinate access-token calls and credential changes."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import ScalarResult, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken
from syna.db import lock_timeout
from syna.errors import DatabaseBusy


def _lock_key(namespace: str, id: uuid.UUID):
    return func.hashtextextended(f"{namespace}:{id}", 0)


async def _try_shared_lock(session: AsyncSession, key) -> None:
    # New shared advisory locks respect a queued exclusive waiter. Calls that
    # already hold the shared lock can finish, letting the change take its turn.
    if not await session.scalar(select(func.pg_try_advisory_xact_lock_shared(key))):
        raise DatabaseBusy()


async def lock_token_owner_for_call(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enter before taking the account or membership row locks."""
    await _try_shared_lock(session, _lock_key("access-token-owner", user_id))


async def lock_token_owner_for_change(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Drain token calls before locking account or membership rows for a change."""
    await session.execute(
        select(func.pg_advisory_xact_lock(_lock_key("access-token-owner", user_id)))
    )


@asynccontextmanager
async def token_call_lock(session: AsyncSession, token_id: uuid.UUID) -> AsyncIterator[None]:
    await _try_shared_lock(session, _lock_key("access-token", token_id))
    async with lock_timeout(session, "5s"):
        yield


async def lock_tokens_for_change[T](
    session: AsyncSession, stmt: Select[tuple[T]]
) -> ScalarResult[T]:
    """Queue changes in token id order, then lock and recheck the matching rows."""
    token_ids = list(
        await session.scalars(
            stmt.with_only_columns(PersonalAccessToken.id)
            .order_by(None)
            .order_by(PersonalAccessToken.id)
        )
    )
    for token_id in token_ids:
        await session.execute(
            select(func.pg_advisory_xact_lock(_lock_key("access-token", token_id)))
        )
    return await session.scalars(
        stmt.where(PersonalAccessToken.id.in_(token_ids))
        .order_by(None)
        .order_by(PersonalAccessToken.id)
        .with_for_update(of=PersonalAccessToken)
        .execution_options(populate_existing=True)
    )
