"""Purge of the attachments whose time in the trash is over."""

from syna import jobs
from syna.db import SessionLocal
from syna.storage import service

# Attachments purged per transaction.
PURGE_BATCH = 500


@jobs.periodic("storage.purge_trash", cron="41 3 * * *")
async def purge_trash() -> None:
    while True:
        async with SessionLocal() as session:
            try:
                purged = await service.purge_trashed(session, limit=PURGE_BATCH)
            finally:
                # Keep what was deleted, also when a blob could not be.
                await session.commit()
        if purged < PURGE_BATCH:
            return
