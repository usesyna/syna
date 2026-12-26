"""The background work of the Slack imports, and its sweeper."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.slack_import import run, service


@jobs.task(service.ANALYZE_TASK, retries=0)
async def analyze(import_id: str) -> None:
    # A failure is recorded on the import itself.
    await run.analyze(uuid.UUID(import_id))


@jobs.task(service.RUN_TASK, retries=0)
async def bring_in(import_id: str) -> None:
    await run.run(uuid.UUID(import_id))


@jobs.task(service.REMOVE_TASK, retries=0)
async def remove(import_id: str) -> None:
    await run.remove(uuid.UUID(import_id))


@jobs.sweeper("slack_import.sweep")
async def sweep(session: AsyncSession) -> int:
    return await service.sweep(session)
