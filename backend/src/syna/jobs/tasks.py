"""Maintenance of the queue itself."""

import logging
from datetime import timedelta

from procrastinate.utils import utcnow
from sqlalchemy import delete, func, text

from syna.db import SessionLocal
from syna.jobs import app, periodic
from syna.jobs.models import JobError

logger = logging.getLogger("syna.jobs")

# Failed jobs and their errors stay visible on the status page this long.
FAILURE_RETENTION = timedelta(days=30)


@periodic("jobs.recover_stalled", cron="* * * * *")
async def recover_stalled() -> None:
    """Put back in the queue the jobs of workers that stopped sending heartbeats."""
    for job in await app.job_manager.get_stalled_jobs():
        if job.queueing_lock is not None and await _is_queued(job.queueing_lock):
            # One job per queueing lock waits at a time, and another one does: this one
            # is left as it is, and a later run puts it back once that one has started.
            # Asked now, it would be closed as failed.
            logger.info("Job %s waits: %s is queued already", job.id, job.queueing_lock)
            continue
        # Not retry_job, which drops a job whose work waits: this one may have stopped
        # half way, so it is kept for a later turn.
        await app.job_manager.retry_job_by_id_async(job.id, retry_at=utcnow())


async def _is_queued(queueing_lock: str) -> bool:
    async with SessionLocal() as session:
        return bool(
            await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM procrastinate_jobs "
                    "WHERE queueing_lock = :lock AND status = 'todo')"
                ),
                {"lock": queueing_lock},
            )
        )


@periodic("jobs.prune", cron="17 3 * * *")
async def prune() -> None:
    hours = int(FAILURE_RETENTION.total_seconds() // 3600)
    await app.job_manager.delete_old_jobs(nb_hours=hours, include_failed=True)
    async with SessionLocal() as session:
        await session.execute(
            delete(JobError).where(JobError.created_at < func.now() - FAILURE_RETENTION)
        )
        await session.commit()
