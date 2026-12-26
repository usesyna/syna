"""Purge of the attachments whose time in the trash is over, or whose owner is deleted,
and the purpose of the attachments stored without one."""

from sqlalchemy import text

from syna import jobs
from syna.db import SessionLocal
from syna.storage import service

# Attachments purged per transaction, at most: turning on a legal hold waits for one.
PURGE_BATCH = 20
# Attachments given their purpose per transaction.
CLASSIFY_BATCH = 1000

# What an attachment is for, from what points at it (as the migration that added the
# column did); a file in memory also takes the access token and the client of its item.
_CLASSIFY = text("""
    UPDATE attachments SET
        purpose = CASE
            WHEN project_id IS NULL THEN 'owned'
            WHEN id IN (SELECT archive_id FROM imports WHERE archive_id IS NOT NULL)
                THEN 'import_archive'
            WHEN id IN (SELECT attachment_id FROM whiteboard_images) THEN 'whiteboard'
            WHEN id IN (
                SELECT cover_attachment_id FROM pages WHERE cover_attachment_id IS NOT NULL
            ) THEN 'cover'
            WHEN id IN (SELECT attachment_id FROM import_assets) THEN 'import_asset'
            WHEN id IN (SELECT attachment_id FROM memory_files WHERE attachment_id IS NOT NULL)
                THEN 'memory_file'
            ELSE 'page'
        END,
        created_by_token_id = coalesce(created_by_token_id, (
            SELECT mi.created_by_token_id FROM memory_files mf
            JOIN memory_items mi ON mi.id = mf.item_id
            WHERE mf.attachment_id = attachments.id ORDER BY mf.id LIMIT 1
        )),
        client_name = coalesce(client_name, (
            SELECT mi.client_name FROM memory_files mf
            JOIN memory_items mi ON mi.id = mf.item_id
            WHERE mf.attachment_id = attachments.id ORDER BY mf.id LIMIT 1
        ))
    WHERE id IN (
        SELECT id FROM attachments WHERE purpose IS NULL ORDER BY id LIMIT :limit
    )
    RETURNING id
""")


async def _purge_due() -> None:
    cursor = failure = None
    while True:
        async with SessionLocal() as session:
            batch = await service.purge_trashed(session, limit=PURGE_BATCH, after=cursor)
            await session.commit()
        cursor, failure = batch.cursor, batch.failure or failure
        if cursor is None:
            break
    if failure is not None:
        # What could be deleted is gone: the rest waits for the next run.
        raise failure


@jobs.periodic("storage.purge_trash", cron="41 3 * * *")
async def purge_trash() -> None:
    await _purge_due()


@jobs.task("storage.purge")
async def purge() -> None:
    """Run the purge now: enqueued when a domain deletes the attachments it owns."""
    await _purge_due()


async def classify_attachments() -> int:
    """Give their purpose to the attachments a writer older than the column stored without
    one (while an upgrade rolled out), a committed batch at a time; returns how many."""
    total = 0
    while True:
        async with SessionLocal() as session:
            classified = len((await session.scalars(_CLASSIFY, {"limit": CLASSIFY_BATCH})).all())
            await session.commit()
        total += classified
        if classified < CLASSIFY_BATCH:
            return total


@jobs.periodic("storage.classify_attachments", cron="* * * * *")
async def classify() -> None:
    await classify_attachments()
