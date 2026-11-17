"""Text extraction of uploaded files, and its sweeper."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.files import service


@jobs.task("files.extract_text")
async def extract_text(file_id: str) -> None:
    async with SessionLocal() as session:
        await service.run_extraction(session, uuid.UUID(file_id))
        await session.commit()


@jobs.sweeper("files.sweep_extractions")
async def sweep_extractions(session: AsyncSession) -> int:
    stale = await service.stale_extractions(session)
    await service.requeue(session, stale)
    return len(stale)
