"""Bound the lock wait on statements that acquire access token locks."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import ScalarResult, Select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import PersonalAccessToken

LOCK_NOT_AVAILABLE = "55P03"


@asynccontextmanager
async def token_lock_timeout(session: AsyncSession) -> AsyncIterator[None]:
    previous = await session.scalar(text("SHOW lock_timeout"))
    await session.execute(text("SET LOCAL lock_timeout = '5s'"))
    yield
    # If the statement failed, its caller rolls back the transaction and the local setting.
    await session.execute(
        text("SELECT set_config('lock_timeout', :previous, true)"), {"previous": previous}
    )


async def lock_tokens_for_change[T](
    session: AsyncSession, stmt: Select[tuple[T]]
) -> ScalarResult[T]:
    """Take FOR UPDATE before changing a token's credential or access columns."""
    async with token_lock_timeout(session):
        return await session.scalars(
            stmt.with_for_update(of=PersonalAccessToken).execution_options(populate_existing=True)
        )
