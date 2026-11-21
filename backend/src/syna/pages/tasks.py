"""Keeping the memory mirror and the references of pages in step with their content,
and the purge of the pages whose time in the trash is over."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, permissions
from syna.db import SessionLocal
from syna.pages import mirror, privacy, service, verification
from syna.pages.models import Page

# A marked page is given this long to be synced before the sweeper takes over.
STALE_AFTER = timedelta(minutes=1)
SWEEP_BATCH = 500


@jobs.task(mirror.SYNC_TASK)
async def sync_memory(*, page_id: str) -> None:
    """Mirror a page that was edited and refresh what it cites. Safe to run twice."""
    async with SessionLocal() as session:
        await mirror.sync_page(session, uuid.UUID(page_id))
        await session.commit()


@jobs.sweeper("pages.sweep_memory_sync", cron="* * * * *")
async def sweep_memory_sync(session: AsyncSession) -> int:
    """Enqueue again the pages still marked after a job should have run."""
    stale = await session.scalars(
        select(Page.id)
        .where(
            permissions.active_project(Page.project_id),
            Page.memory_sync_requested_at < func.now() - STALE_AFTER,
        )
        .order_by(Page.memory_sync_requested_at)
        .limit(SWEEP_BATCH)
    )
    page_ids = list(stale)
    for page_id in page_ids:
        await jobs.enqueue(
            session, sync_memory, idempotency_key=mirror.sync_key(page_id), page_id=page_id
        )
    return len(page_ids)


@jobs.periodic("pages.purge_trash", cron="23 3 * * *")
async def purge_trash() -> None:
    async with SessionLocal() as session:
        await privacy.trash_closed(session)
        await service.purge_expired_trash(session)
        await session.commit()


@jobs.periodic("pages.notify_verification_expiry", cron="* * * * *")
async def notify_verification_expiry() -> None:
    async with SessionLocal() as session:
        await verification.notify_expired(session)
        await session.commit()
