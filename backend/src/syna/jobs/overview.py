"""What the instance admin sees of the queue: workers, depth, failures and retry."""

from datetime import datetime

from procrastinate import sql
from procrastinate.exceptions import UniqueViolation
from procrastinate.manager import QUEUEING_LOCK_CONSTRAINT
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.jobs import app, same_work_waits
from syna.jobs.worker import HEARTBEAT_INTERVAL

# A worker whose last heartbeat is older than this is considered gone.
WORKER_TIMEOUT_SECONDS = HEARTBEAT_INTERVAL * 6


class WorkerHeartbeat(BaseModel):
    id: int
    last_heartbeat: datetime


class QueueDepth(BaseModel):
    task_name: str
    queue: str
    waiting: int
    running: int
    failed: int


class FailedJob(BaseModel):
    id: int
    task_name: str
    queue: str
    attempts: int
    failed_at: datetime | None
    error: str | None


async def workers(session: AsyncSession) -> list[WorkerHeartbeat]:
    """Workers alive now, most recent heartbeat first."""
    rows = await session.execute(
        text(
            "SELECT id, last_heartbeat FROM procrastinate_workers "
            "WHERE last_heartbeat > now() - make_interval(secs => :timeout) "
            "ORDER BY last_heartbeat DESC"
        ),
        {"timeout": WORKER_TIMEOUT_SECONDS},
    )
    return [WorkerHeartbeat.model_validate(row, from_attributes=True) for row in rows]


async def queue_depth(session: AsyncSession) -> list[QueueDepth]:
    rows = await session.execute(
        text(
            "SELECT task_name, queue_name AS queue, "
            "count(*) FILTER (WHERE status = 'todo') AS waiting, "
            "count(*) FILTER (WHERE status = 'doing') AS running, "
            "count(*) FILTER (WHERE status = 'failed') AS failed "
            "FROM procrastinate_jobs WHERE status IN ('todo', 'doing', 'failed') "
            "GROUP BY task_name, queue_name ORDER BY task_name, queue_name"
        )
    )
    return [QueueDepth.model_validate(row, from_attributes=True) for row in rows]


async def failed_jobs(session: AsyncSession, *, limit: int = 50) -> list[FailedJob]:
    """Jobs that exhausted their retries, most recent failure first, with their last error."""
    rows = await session.execute(
        text(
            "SELECT j.id, j.task_name, j.queue_name AS queue, j.attempts, "
            "e.created_at AS failed_at, e.error "
            "FROM procrastinate_jobs j "
            "LEFT JOIN LATERAL (SELECT created_at, error FROM job_errors "
            "  WHERE job_id = j.id ORDER BY created_at DESC LIMIT 1) e ON true "
            "WHERE j.status = 'failed' "
            "ORDER BY e.created_at DESC NULLS LAST, j.id DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [FailedJob.model_validate(row, from_attributes=True) for row in rows]


class AlreadyQueued(Exception):
    """The work of a failed job waits in the queue already: its entry was removed, in the
    session's transaction."""


class Blocked(Exception):
    """A job with the queueing lock of a failed one waits to do something else."""


async def retry_failed_job(session: AsyncSession, job_id: int) -> bool:
    """Put a failed job back in the queue, in the session's transaction. False if not failed."""
    status = await session.scalar(
        text("SELECT status::text FROM procrastinate_jobs WHERE id = :id FOR UPDATE"),
        {"id": job_id},
    )
    if status != "failed":
        return False
    try:
        # A waiting job with the same queueing lock fails the update: keep the transaction
        # usable. The savepoint is emitted when the connection is requested inside the block.
        async with session.begin_nested():
            connection = await (await session.connection()).get_raw_connection()
            await app.connector.execute_query_one_async_with_connection(
                connection.driver_connection,
                query=sql.queries["retry_job"],
                job_id=job_id,
                retry_at=None,
                new_priority=None,
                new_queue_name=None,
                new_lock=None,
            )
    except UniqueViolation as exc:
        if exc.constraint_name != QUEUEING_LOCK_CONSTRAINT:
            raise
        if not await same_work_waits(session, job_id):
            raise Blocked from exc
        await session.execute(text("DELETE FROM procrastinate_jobs WHERE id = :id"), {"id": job_id})
        raise AlreadyQueued from exc
    return True
