"""Purge of the attachments whose time in the trash is over."""

from syna import jobs
from syna.db import SessionLocal
from syna.storage import service
from syna.storage.backend import get_storage


@jobs.periodic("storage.purge_trash", cron="41 3 * * *")
async def purge_trash() -> None:
    storage = get_storage()
    while True:
        async with SessionLocal() as session:
            keys = await service.purge_trashed(session)
            await session.commit()
        for key in keys:
            await storage.delete(key)
        if not keys:
            return
