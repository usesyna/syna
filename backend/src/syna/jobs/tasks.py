"""Maintenance of the queue itself."""

from datetime import timedelta

from sqlalchemy import delete, func

from syna.db import SessionLocal
from syna.jobs import app, periodic
from syna.jobs.models import JobError

# Failed jobs and their errors stay visible on the status page this long.
FAILURE_RETENTION = timedelta(days=30)


@periodic("jobs.recover_stalled", cron="* * * * *")
async def recover_stalled() -> None:
    """Put back in the queue the jobs of workers that stopped sending heartbeats."""
    for job in await app.job_manager.get_stalled_jobs():
        await app.job_manager.retry_job(job)


@periodic("jobs.prune", cron="17 3 * * *")
async def prune() -> None:
    hours = int(FAILURE_RETENTION.total_seconds() // 3600)
    await app.job_manager.delete_old_jobs(nb_hours=hours, include_failed=True)
    async with SessionLocal() as session:
        await session.execute(
            delete(JobError).where(JobError.created_at < func.now() - FAILURE_RETENTION)
        )
        await session.commit()
