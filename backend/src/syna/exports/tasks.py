"""Building exports, removing expired ones, and queueing again builds that stopped."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.exports import service


# Not retried: a failed build is marked failed, and the person can request another.
@jobs.task("exports.build", retries=0)
async def build_export(export_id: str) -> None:
    async with SessionLocal() as session:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await service.build(session, uuid.UUID(export_id))


@jobs.periodic("exports.expire", cron="*/15 * * * *")
async def expire_exports() -> None:
    async with SessionLocal() as session:
        await service.expire(session)
        await session.commit()


@jobs.sweeper("exports.sweep_builds")
async def sweep_builds(session: AsyncSession) -> int:
    stale = await service.stale_builds(session)
    await service.requeue(session, stale)
    return len(stale)
