"""Background jobs: a PostgreSQL-backed queue (Procrastinate) run by ``syna worker``.

Public API
----------
Declaring work, at module level in ``syna/<domain>/tasks.py`` (the worker
imports every such module, see ``syna.domains``):

* :func:`task`: ``@task("memory.embed_item")`` on an ``async def`` that takes
  keyword arguments. Failed runs are retried with exponential backoff (4, 16,
  64, 256 and 1024 seconds by default; ``retries=0`` disables it), and every
  failure is recorded for the status page. Name tasks ``<domain>.<verb>`` and
  never rename one: queued jobs refer to it by name.
* :func:`periodic`: ``@periodic("memory.digest", cron="0 6 * * *")`` on an
  ``async def`` without arguments. Runs once per tick across all workers; a
  failed run is not retried, the next tick runs it again.
* :func:`sweeper`: ``@sweeper("memory.sweep_embeddings")`` on an
  ``async def (session) -> int`` that re-enqueues stale work (see below). It
  runs every five minutes by default and its session is committed for it.

Enqueueing:

* :func:`enqueue`: ``await enqueue(session, embed_item, item_id=item.id,
  idempotency_key=f"embed:{item.id}")``. The job is written in the session's
  transaction: workers see it once the caller commits, and it disappears if
  the transaction rolls back. Arguments are stored as JSON (UUIDs and dates
  become strings). With an ``idempotency_key``, at most one job with that key
  waits in the queue: enqueueing again while one waits returns ``None``
  instead of a job id. ``delay`` postpones the job. Jobs with the same ``lock`` run one at
  a time across all workers; a lower ``priority`` lets the others go first.

Extensions declare tasks without importing this module, through
``registry.add_task(func, name=..., cron=None, queue="default", retries=5)``,
and enqueue them by name.

Operations: :mod:`syna.jobs.worker` runs the worker (``syna worker``, ``make
worker``); :mod:`syna.jobs.overview` reads the queue, the workers' heartbeats
and the failures for the status page, and retries a failed job.

Reliability pattern
-------------------
A job can still be lost after its transaction: it can exhaust its retries, be
deleted by an operator, or never be written when a code path forgets it. Work
that must eventually happen is therefore driven by the data, never by the
queue alone:

1. the row carries a state column (``embedding_state = 'pending'``) and the
   time it entered that state, set in the same transaction as the change;
2. the change enqueues the job with an idempotency key naming the row;
3. the task re-reads the row, does nothing when the state is no longer
   pending, and sets the final state in the transaction of its result, so
   running it twice is harmless;
4. a :func:`sweeper` selects the rows pending for longer than a run should
   take and enqueues them again with the same key::

       @jobs.sweeper("memory.sweep_embeddings")
       async def sweep_embeddings(session: AsyncSession) -> int:
           stale = await session.scalars(
               select(MemoryItem.id).where(
                   MemoryItem.embedding_state == "pending",
                   MemoryItem.embedding_requested_at < func.now() - timedelta(minutes=10),
               ).limit(500)
           )
           ids = list(stale)
           for item_id in ids:
               await jobs.enqueue(session, embed_item, item_id=item_id,
                                  idempotency_key=f"embed:{item_id}")
           return len(ids)
"""

import logging
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from procrastinate import App, JobContext, PsycopgConnector, RetryStrategy
from procrastinate.exceptions import AlreadyEnqueued
from procrastinate.jobs import Job
from procrastinate.manager import JobManager
from pydantic_core import to_jsonable_python
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import domains
from syna.config import get_settings
from syna.db import SessionLocal
from syna.extensions import registry
from syna.jobs.models import JobError

__all__ = ["DEFAULT_QUEUE", "Task", "app", "enqueue", "load_tasks", "periodic", "sweeper", "task"]

logger = logging.getLogger("syna.jobs")

DEFAULT_QUEUE = "default"
DEFAULT_RETRIES = 5
_BACKOFF_BASE = 4  # seconds; the n-th retry waits base ** n
_MAX_ERROR_LENGTH = 4000


def _conninfo() -> str:
    url = make_url(get_settings().database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


async def same_work_waits(session: AsyncSession, job_id: int) -> bool:
    """Whether a job waits with the queueing lock, the task and the arguments of this one.
    The lock alone does not tell: two AI fills of a cell share it, whoever asked and how.
    One that waited a moment ago may have just started: it counts when none waits now."""
    return bool(
        await session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM procrastinate_jobs this "
                "JOIN procrastinate_jobs other ON other.queueing_lock = this.queueing_lock "
                "AND other.task_name = this.task_name AND other.args = this.args "
                "WHERE this.id = :id AND other.id <> this.id AND (other.status = 'todo' "
                "OR other.status = 'doing' AND NOT EXISTS (SELECT 1 FROM procrastinate_jobs next "
                "WHERE next.queueing_lock = this.queueing_lock AND next.status = 'todo')))"
            ),
            {"id": job_id},
        )
    )


class _JobManager(JobManager):
    async def retry_job(self, job: Job, *args: Any, **kwargs: Any) -> None:
        """The retry a worker asks for after a failed run. One job per queueing lock
        waits at a time, so this one cannot wait next to another: it leaves the queue when
        that one does the same work, and is kept as failed when it does something else."""
        await super().retry_job(job, *args, **kwargs)
        if job.queueing_lock is None:
            return
        async with SessionLocal() as session:
            # The queue closes as failed the job it cannot put back next to the other.
            closed = await session.scalar(
                text("SELECT status = 'failed' FROM procrastinate_jobs WHERE id = :id"),
                {"id": job.id},
            )
            if not closed:
                return
            logger.info("Job %s is not retried: %s is queued already", job.id, job.queueing_lock)
            if await same_work_waits(session, job.id):
                await session.execute(
                    text("DELETE FROM procrastinate_jobs WHERE id = :id"), {"id": job.id}
                )
                await session.commit()


# The connector opens its pool only in the worker; enqueueing uses the caller's connection.
app = App(connector=PsycopgConnector(conninfo=_conninfo()))
app.job_manager = _JobManager(app.connector)


@dataclass(frozen=True, slots=True)
class Task:
    """A declared task. ``func`` is the undecorated function, handy in tests."""

    name: str
    func: Callable[..., Awaitable[Any]]
    queue: str = DEFAULT_QUEUE


async def _record_error(job: Job, exc: BaseException) -> None:
    error = "".join(traceback.format_exception_only(exc)).strip()[:_MAX_ERROR_LENGTH]
    try:
        async with SessionLocal() as session:
            session.add(
                JobError(job_id=job.id, task_name=job.task_name, attempt=job.attempts, error=error)
            )
            await session.commit()
    except Exception:
        logger.exception("Could not record the failure of job %s", job.id)


def _declare(
    func: Callable[..., Awaitable[Any]],
    *,
    name: str,
    queue: str = DEFAULT_QUEUE,
    retries: int = DEFAULT_RETRIES,
    cron: str | None = None,
) -> Task:
    if name in app.tasks:
        raise ValueError(f"A task named {name!r} is already declared")

    async def run(context: JobContext, **kwargs: Any) -> None:
        if cron is not None:
            kwargs.pop("timestamp", None)  # added by the periodic scheduler
        try:
            await func(**kwargs)
        except Exception as exc:
            await _record_error(context.job, exc)
            raise

    retry = (
        RetryStrategy(max_attempts=retries, exponential_wait=_BACKOFF_BASE) if retries else False
    )
    declared = app.task(run, name=name, queue=queue, retry=retry, pass_context=True)
    if cron is not None:
        app.periodic(cron=cron)(declared)
    return Task(name=name, func=func, queue=queue)


def task(
    name: str, *, queue: str = DEFAULT_QUEUE, retries: int = DEFAULT_RETRIES
) -> Callable[[Callable[..., Awaitable[Any]]], Task]:
    """Declare an ``async def`` as a task that can be enqueued."""
    return lambda func: _declare(func, name=name, queue=queue, retries=retries)


def periodic(
    name: str, *, cron: str, queue: str = DEFAULT_QUEUE
) -> Callable[[Callable[[], Awaitable[Any]]], Task]:
    """Declare an ``async def`` without arguments that runs on a cron schedule."""
    return lambda func: _declare(func, name=name, queue=queue, retries=0, cron=cron)


def sweeper(
    name: str, *, cron: str = "*/5 * * * *"
) -> Callable[[Callable[[AsyncSession], Awaitable[int]]], Task]:
    """Declare a periodic ``async def (session) -> int`` that re-enqueues stale work."""

    def decorator(func: Callable[[AsyncSession], Awaitable[int]]) -> Task:
        async def sweep() -> None:
            async with SessionLocal() as session:
                count = await func(session)
                await session.commit()
            if count:
                logger.info("Sweeper %s enqueued %d stale item(s) again", name, count)

        return periodic(name, cron=cron)(sweep)

    return decorator


_tasks_loaded = False


def load_tasks() -> None:
    """Declare the tasks of every domain and extension. Safe to call more than once."""
    global _tasks_loaded
    if _tasks_loaded:
        return
    _tasks_loaded = True
    domains.import_tasks()
    for registration in registry.tasks:
        _declare(
            registration.func,
            name=registration.name,
            queue=registration.queue,
            retries=registration.retries,
            cron=registration.cron,
        )


async def enqueue(
    session: AsyncSession,
    target: Task | str,
    /,
    *,
    idempotency_key: str | None = None,
    delay: timedelta | None = None,
    lock: str | None = None,
    priority: int = 0,
    **kwargs: Any,
) -> int | None:
    """Add a job in the session's transaction. Returns its id, or ``None`` when one with
    the same idempotency key is already waiting."""
    load_tasks()
    name = target if isinstance(target, str) else target.name
    arguments = to_jsonable_python(kwargs)

    async def defer() -> int:
        connection = await (await session.connection()).get_raw_connection()
        deferrer = app.configure_task(
            name,
            queueing_lock=idempotency_key,
            lock=lock,
            priority=priority,
            schedule_at=datetime.now(UTC) + delay if delay else None,
            connection=connection.driver_connection,
        )
        return await deferrer.defer_async(**arguments)

    if idempotency_key is None:
        return await defer()
    try:
        # A duplicate key fails the insert: keep the caller's transaction usable. The
        # savepoint is emitted when the connection is requested inside the block.
        async with session.begin_nested():
            return await defer()
    except AlreadyEnqueued:
        return None


async def resume_deferred(session: AsyncSession, task_name: str, lock_prefix: str) -> None:
    """Make the waiting jobs with this queueing-lock prefix due now."""
    await session.execute(
        text(
            "UPDATE procrastinate_jobs SET scheduled_at = now() "
            "WHERE task_name = :task AND status = 'todo' AND scheduled_at > now() "
            "AND starts_with(queueing_lock, :prefix)"
        ),
        {"task": task_name, "prefix": lock_prefix},
    )
