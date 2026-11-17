"""The background run of an import, and its sweeper."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.imports import service


@jobs.task("imports.run", retries=0)
async def run(import_id: str) -> None:
    # A failure is recorded on the import itself; the person starts it again.
    await service.run_import(uuid.UUID(import_id))


@jobs.sweeper("imports.sweep")
async def sweep(session: AsyncSession) -> int:
    return await service.sweep(session)
