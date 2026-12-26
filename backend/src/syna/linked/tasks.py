"""Telling other servers that a link ended."""

import uuid

from sqlalchemy import func, select

from syna import jobs
from syna.db import SessionLocal
from syna.linked import service
from syna.linked.models import LinkedServerRevocation


@jobs.task("linked.revoke_grant", retries=0)
async def revoke_linked_grant(*, revocation_id: str) -> None:
    await service.settle(uuid.UUID(revocation_id))


@jobs.periodic("linked.retry_revocations", cron="*/5 * * * *")
async def retry_linked_revocations() -> None:
    """The servers that did not answer yet, less and less often."""
    async with SessionLocal() as session:
        due = await session.scalars(
            select(LinkedServerRevocation.id)
            .where(LinkedServerRevocation.next_attempt_at <= func.now())
            .order_by(LinkedServerRevocation.next_attempt_at)
            .limit(50)
        )
        waiting = list(due)
    for revocation_id in waiting:
        await service.settle(revocation_id)
