"""Reading the page behind a captured link, mail sent to capture addresses, and sweepers."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.capture import inbound, service
from syna.db import SessionLocal


@jobs.task("capture.fetch_page")
async def fetch_page(capture_id: str) -> None:
    async with SessionLocal() as session:
        await service.run_fetch(session, uuid.UUID(capture_id))
        await session.commit()


@jobs.sweeper("capture.sweep_fetches")
async def sweep_fetches(session: AsyncSession) -> int:
    await service.give_up_stalled(session)
    stale = await service.stale_fetches(session)
    await service.requeue(session, stale)
    return len(stale)


@jobs.task("capture.purge_files")
async def purge_files(keys: list[str]) -> None:
    await service.purge_files(keys)


# Failures are tried again by the queue: the provider may be down for a while.
@jobs.task("capture.receive_resend")
async def receive_resend(email_id: str) -> None:
    async with SessionLocal() as session:
        await inbound.receive_from_resend(session, email_id)
        await session.commit()


@jobs.periodic("capture.poll_mailbox", cron="* * * * *")
async def poll_mailbox() -> None:
    async with SessionLocal() as session:
        await inbound.poll_mailbox(session)
        await session.commit()
