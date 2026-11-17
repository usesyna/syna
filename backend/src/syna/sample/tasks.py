"""Filling the sample workspaces created from the web app."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.sample import service


@jobs.task(service.FILL_TASK, retries=0)
async def fill(*, workspace_id: str) -> None:
    """Add the sample content. Not retried: a failure leaves the sample ``failed``."""
    async with SessionLocal() as session:
        await service.fill_sample_workspace(session, uuid.UUID(workspace_id))


@jobs.sweeper("sample.sweep_stalled")
async def sweep_stalled(session: AsyncSession) -> int:
    """Samples whose job was lost would stay ``creating`` forever: mark them failed."""
    await service.fail_stalled(session)
    return 0
