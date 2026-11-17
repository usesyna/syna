"""Whiteboards: the memory mirror and the trash retention."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.storage import service as storage
from syna.whiteboards import service


@jobs.task("whiteboards.mirror")
async def mirror(whiteboard_id: uuid.UUID | str) -> None:
    """Copy the text of a whiteboard into the memory when it changed since the last copy."""
    async with SessionLocal() as session:
        await service.refresh_mirror(session, uuid.UUID(str(whiteboard_id)))
        await session.commit()


@jobs.sweeper("whiteboards.sweep_mirrors")
async def sweep_mirrors(session: AsyncSession) -> int:
    """Enqueue again the mirrors that stayed pending: a lost job never loses the text."""
    stale = await service.stale_mirrors(session)
    for whiteboard_id in stale:
        await service.enqueue_mirror(session, whiteboard_id)
    return len(stale)


@jobs.periodic("whiteboards.purge_trash", cron="47 3 * * *")
async def purge_trash() -> None:
    async with SessionLocal() as session:
        _, keys = await service.purge_expired_trash(session)
        await session.commit()
    await storage.delete_blobs(keys)
