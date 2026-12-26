"""Text extraction of uploaded files, the reading of scans, and their sweeper."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.files import service


@jobs.task("files.extract_text")
async def extract_text(file_id: str) -> None:
    async with SessionLocal() as session:
        await service.run_extraction(session, uuid.UUID(file_id))
        await session.commit()


@jobs.task(service.SCAN_TASK, retries=0)
async def read_scan(file_id: str, until: str | None = None) -> None:
    """Not retried: the sweeper queues again what is still waiting."""
    if until is not None:
        await service.run_scan(uuid.UUID(file_id), until=datetime.fromisoformat(until))
        return
    async with SessionLocal() as session:
        turn = await service.next_scan(session)
        await session.commit()
    if turn is not None:
        await service.run_scan(turn)


@jobs.periodic("files.reread_scans", cron="30 0 * * *")
async def reread_scans() -> None:
    """At night, read the scans stored before Syna could."""
    async with SessionLocal() as session:
        await service.queue_rereads(session, until=datetime.now(UTC) + timedelta(hours=5))
        await session.commit()


@jobs.sweeper("files.sweep_extractions")
async def sweep_extractions(session: AsyncSession) -> int:
    stale = await service.stale_extractions(session)
    await service.requeue(session, stale)
    return len(stale)
