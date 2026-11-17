"""Reading the page behind a captured link, and its sweeper."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.capture import service
from syna.db import SessionLocal


@jobs.task("capture.fetch_page")
async def fetch_page(capture_id: str) -> None:
    async with SessionLocal() as session:
        await service.run_fetch(session, uuid.UUID(capture_id))
        await session.commit()


@jobs.sweeper("capture.sweep_fetches")
async def sweep_fetches(session: AsyncSession) -> int:
    await service.give_up_stalled(session)
    stale = await service.stale_fetches(session)
    await service.requeue(session, stale)
    return len(stale)
