"""Keeping the memory mirror and the references of pages in step with their content,
and the purge of the pages whose time in the trash is over."""

import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, permissions
from syna.db import SessionLocal
from syna.instance.models import InstanceSetting
from syna.pages import dates, document, mirror, privacy, references, service, verification
from syna.pages.models import Page, PageReference, ReferenceTarget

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


@jobs.periodic("pages.notify_dates", cron="* * * * *")
async def notify_dates() -> None:
    async with SessionLocal() as session:
        await dates.notify_due(session)
        await session.commit()


@jobs.periodic("pages.notify_verification_expiry", cron="* * * * *")
async def notify_verification_expiry() -> None:
    async with SessionLocal() as session:
        await verification.notify_expired(session)
        await session.commit()


# Set by the migration that indexed the files pages show (e65ee18b7d27): a page written
# while writers older than it still ran (an upgrade rolling out) may lack those references,
# and one of their syncs may have removed the ones it added.
RECONCILE_KEY = "pages.reconcile_attachment_references"
# Long enough after the upgrade for the older writers to be gone.
RECONCILE_AFTER = timedelta(minutes=5)
RECONCILE_BATCH = 200


async def reconcile_attachment_references() -> int:
    """Once the upgrade is rolled out, mark for sync every page whose stored content shows
    a file its references lack: its sync, under the page's lock, adds them. A committed
    batch of pages at a time; returns how many were marked."""
    async with SessionLocal() as session:
        due = await session.scalar(
            select(InstanceSetting.id).where(
                InstanceSetting.key == RECONCILE_KEY,
                InstanceSetting.updated_at < func.now() - RECONCILE_AFTER,
            )
        )
    if due is None:
        return 0
    stored = (
        select(func.count()).where(PageReference.page_id == Page.id).correlate(Page)
    ).scalar_subquery()
    shown = (
        select(func.array_agg(PageReference.target_id))
        .where(
            PageReference.page_id == Page.id,
            PageReference.target_type == ReferenceTarget.ATTACHMENT,
        )
        .correlate(Page)
    ).scalar_subquery()
    after, marked = uuid.UUID(int=0), 0
    while True:
        async with SessionLocal() as session:
            rows = (
                await session.execute(
                    select(Page.id, Page.content_json, stored.label("stored"), shown.label("shown"))
                    .where(Page.content_json.is_not(None), Page.id > after)
                    .order_by(Page.id)
                    .limit(RECONCILE_BATCH)
                )
            ).all()
            if not rows:
                break
            for row in rows:
                # A page at the cap of its references keeps the ones its sync chose.
                lacking = document.attachment_ids(row.content_json) - set(row.shown or ())
                if lacking and row.stored < references.MAX_REFERENCES:
                    await mirror.request_sync(session, row.id)
                    marked += 1
            await session.commit()
        after = rows[-1].id
    async with SessionLocal() as session:
        await session.execute(delete(InstanceSetting).where(InstanceSetting.id == due))
        await session.commit()
    return marked


@jobs.periodic("pages.reconcile_attachment_references", cron="*/5 * * * *")
async def reconcile() -> None:
    await reconcile_attachment_references()
