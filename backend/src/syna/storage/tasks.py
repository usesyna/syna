"""Purge of the attachments whose time in the trash is over, or whose owner is deleted."""

from syna import jobs
from syna.db import SessionLocal
from syna.storage import service

# Attachments purged per transaction.
PURGE_BATCH = 500


async def _purge_due() -> None:
    while True:
        async with SessionLocal() as session:
            try:
                purged = await service.purge_trashed(session, limit=PURGE_BATCH)
            finally:
                # Keep what was deleted, also when a blob could not be.
                await session.commit()
        if purged < PURGE_BATCH:
            return


@jobs.periodic("storage.purge_trash", cron="41 3 * * *")
async def purge_trash() -> None:
    await _purge_due()


@jobs.task("storage.purge")
async def purge() -> None:
    """Run the purge now: enqueued when a domain deletes the attachments it owns."""
    await _purge_due()
