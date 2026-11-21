"""Expiry and recovery of workspace and project deletion."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.workspaces import trash


@jobs.task("workspaces.purge_trash")
async def purge_trash(kind: trash.TrashKind, target_id: str) -> None:
    async with SessionLocal() as session:
        await trash.purge(session, kind, uuid.UUID(target_id))
        await session.commit()


@jobs.sweeper("workspaces.sweep_trash")
async def sweep_trash(session: AsyncSession) -> int:
    return await trash.sweep(session)
