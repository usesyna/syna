"""Starting the reviews that are due, and carrying on those that are open."""

import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.reviews import running

logger = logging.getLogger(__name__)


@jobs.periodic("reviews.go_on", cron="35 * * * *")
async def go_on() -> None:
    async with SessionLocal() as session:
        started, open_ones = await running.due(session), await running.going(session)
    await _each(started, running.start_due)
    await _each(open_ones, running.go_on)


async def _each(
    ids: list[uuid.UUID], do: Callable[[AsyncSession, uuid.UUID], Awaitable[None]]
) -> None:
    for each in ids:
        try:
            async with SessionLocal() as session:
                await do(session, each)
                await session.commit()
        except Exception:
            # Tried again in an hour. The other workspaces do not wait for it.
            logger.exception("The review of the accesses failed for %s", each)
