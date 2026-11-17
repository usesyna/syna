"""Purge of the memory items whose time in the trash is over."""

from syna import jobs
from syna.db import SessionLocal
from syna.memory import service

# Trashed items purged per transaction.
PURGE_BATCH = 1000


@jobs.periodic("memory.purge_trash", cron="29 3 * * *")
async def purge_trash() -> None:
    while True:
        async with SessionLocal() as session:
            purged = await service.purge_expired(session, limit=PURGE_BATCH)
            await session.commit()
        if purged < PURGE_BATCH:
            return
