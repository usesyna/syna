"""Background jobs: transactional enqueue, idempotency, the worker, retries and failures."""

import asyncio
import contextlib
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from procrastinate import periodic
from procrastinate.worker import Worker
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli, jobs
from syna.db import SessionLocal
from syna.extensions import registry
from syna.instance.models import InstanceSetting
from syna.jobs import overview, tasks, worker
from syna.jobs.models import JobError

from .search_support import run_jobs

calls: list[dict] = []


@jobs.task("test.record")
async def record(**kwargs) -> None:
    calls.append(kwargs)


@jobs.task("test.explode", retries=0)
async def explode(reason: str) -> None:
    raise RuntimeError(f"cannot do it: {reason}")


@jobs.task("test.flaky", retries=2)
async def flaky() -> None:
    raise RuntimeError("try again later")


@jobs.task("test.asked_again", retries=2)
async def asked_again(run: str, twin: str) -> None:
    calls.append({"run": run})
    if run != "first":
        return
    # The same work is asked again while this run goes on, then the run fails.
    async with SessionLocal() as session:
        await jobs.enqueue(
            session,
            asked_again,
            idempotency_key="again",
            delay=timedelta(hours=1),
            run=twin,
            twin=twin,
        )
        await session.commit()
    raise RuntimeError("try again later")


@jobs.sweeper("test.sweep", cron="0 0 1 1 *")
async def sweep(session: AsyncSession) -> int:
    await jobs.enqueue(session, record, idempotency_key="swept", source="sweeper")
    return 1


@pytest.fixture(autouse=True)
def _reset_calls() -> None:
    calls.clear()


async def _jobs(session: AsyncSession) -> list:
    """The jobs of the tasks of this module."""
    rows = await session.execute(
        text(
            "SELECT id, task_name, status::text AS status, args, attempts, scheduled_at, "
            "queueing_lock FROM procrastinate_jobs WHERE task_name LIKE 'test.%' ORDER BY id"
        )
    )
    return list(rows)


async def test_a_job_is_queued_only_when_its_transaction_commits(db: AsyncSession) -> None:
    item_id = uuid.uuid4()
    await jobs.enqueue(db, record, item_id=item_id)
    await db.rollback()
    assert await _jobs(db) == []

    job_id = await jobs.enqueue(db, record, item_id=item_id)
    db.add(InstanceSetting(key="unrelated", value=1))
    await db.commit()

    [job] = await _jobs(db)
    assert job.id == job_id
    assert (job.task_name, job.status) == ("test.record", "todo")
    # Arguments are stored as JSON.
    assert job.args == {"item_id": str(item_id)}


async def test_an_idempotency_key_keeps_a_single_waiting_job(db: AsyncSession) -> None:
    first = await jobs.enqueue(db, "test.record", idempotency_key="embed:1", n=1)
    await db.commit()

    again = await jobs.enqueue(db, record, idempotency_key="embed:1", n=2)
    other = await jobs.enqueue(db, record, idempotency_key="embed:2", n=3)
    # The transaction of the caller is still usable after the duplicate.
    db.add(InstanceSetting(key="still_usable", value=True))
    await db.commit()

    assert first is not None
    assert again is None
    assert other is not None
    assert [job.queueing_lock for job in await _jobs(db)] == ["embed:1", "embed:2"]
    assert await db.scalar(
        select(InstanceSetting.value).where(InstanceSetting.key == "still_usable")
    )


async def test_the_worker_runs_jobs_and_removes_them_when_done(db: AsyncSession) -> None:
    await jobs.enqueue(db, record, n=1)
    await jobs.enqueue(db, record, n=2)
    await db.commit()

    await worker.run(wait=False)

    assert sorted(call["n"] for call in calls) == [1, 2]
    assert await _jobs(db) == []
    assert await overview.queue_depth(db) == []


async def test_a_failed_job_keeps_its_error_and_can_be_retried(db: AsyncSession) -> None:
    job_id = await jobs.enqueue(db, explode, reason="disk full")
    await db.commit()

    await worker.run(wait=False)

    [job] = await _jobs(db)
    assert job.status == "failed"
    [failed] = await overview.failed_jobs(db)
    assert (failed.id, failed.task_name, failed.attempts) == (job_id, "test.explode", 1)
    assert failed.error == "RuntimeError: cannot do it: disk full"
    assert failed.failed_at is not None
    assert [(d.task_name, d.failed) for d in await overview.queue_depth(db)] == [
        ("test.explode", 1)
    ]

    assert await overview.retry_failed_job(db, job_id) is True
    await db.commit()
    [job] = await _jobs(db)
    assert (job.status, job.attempts) == ("todo", 2)
    assert await overview.retry_failed_job(db, job_id) is False


async def test_the_helper_that_runs_jobs_fails_the_test_when_a_job_failed(
    db: AsyncSession,
) -> None:
    """``run_jobs`` of the test helpers: a job that fails is not left to its retry."""
    await jobs.enqueue(db, explode, reason="disk full")
    await db.commit()
    with pytest.raises(AssertionError, match="RuntimeError: cannot do it: disk full"):
        await run_jobs()

    # A test that expects the failure says so; what failed before the call does not count.
    await jobs.enqueue(db, explode, reason="again")
    await jobs.enqueue(db, record, n=1)
    await db.commit()
    await run_jobs(failing=["test.explode"])
    await jobs.enqueue(db, record, n=2)
    await db.commit()
    await run_jobs()
    assert sorted(call["n"] for call in calls) == [1, 2]


async def _periodic_defers(session: AsyncSession) -> int:
    return await session.scalar(text("SELECT count(*) FROM procrastinate_periodic_defers"))


async def test_workers_of_tests_defer_periodic_tasks_only_when_asked(db: AsyncSession) -> None:
    await worker.run(wait=False)

    # Some domain tasks run every minute: a worker that deferred them would have.
    assert await _periodic_defers(db) == 0
    assert await overview.queue_depth(db) == []


async def test_a_test_can_ask_for_the_periodic_tasks(
    db: AsyncSession, periodic_tasks, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The deferrer of a worker, run on its own for one round: it defers what is due (tasks
    # run every minute always are), then waits for the next tick, where it is stopped.
    round_done = asyncio.Event()

    async def stop_after_the_round(self: periodic.PeriodicDeferrer, next_tick: float) -> None:
        round_done.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(periodic.PeriodicDeferrer, "wait", stop_after_the_round)
    jobs.load_tasks()
    async with jobs.app.open_async():
        deferrer = asyncio.create_task(Worker._periodic_deferrer(SimpleNamespace(app=jobs.app)))
        waiting = asyncio.create_task(round_done.wait())
        try:
            await asyncio.wait({deferrer, waiting}, return_when=asyncio.FIRST_COMPLETED)
            assert round_done.is_set(), "the deferrer stopped before deferring anything"
        finally:
            for task in (deferrer, waiting):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    assert await _periodic_defers(db) > 0


async def test_failed_runs_are_retried_later_with_backoff(db: AsyncSession) -> None:
    await jobs.enqueue(db, flaky)
    await db.commit()

    await worker.run(wait=False)

    [job] = await _jobs(db)
    assert (job.status, job.attempts) == ("todo", 1)
    waited = (job.scheduled_at - (await db.scalar(text("SELECT now()")))).total_seconds()
    assert 0 < waited <= 4
    errors = (await db.scalars(select(JobError.error))).all()
    assert errors == ["RuntimeError: try again later"]


async def test_a_failed_run_whose_work_was_asked_again_leaves_it_to_the_waiting_job(
    db: AsyncSession,
) -> None:
    await jobs.enqueue(db, asked_again, idempotency_key="again", run="first", twin="first")
    await db.commit()

    await worker.run(wait=False)

    [job] = await _jobs(db)
    assert (job.args["run"], job.status, job.attempts) == ("first", "todo", 0)
    assert (await db.scalars(select(JobError.error))).all() == ["RuntimeError: try again later"]
    assert await overview.failed_jobs(db) == []


async def test_the_same_work_counts_as_waiting_when_it_has_just_started(db: AsyncSession) -> None:
    again = {"idempotency_key": "again", "run": "first", "twin": "first"}
    job_id = await jobs.enqueue(db, asked_again, **again)
    await db.execute(text("UPDATE procrastinate_jobs SET status = 'failed'"))
    twin = await jobs.enqueue(db, asked_again, **again)
    started = text("UPDATE procrastinate_jobs SET status = 'doing' WHERE id = :id")
    await db.execute(started, {"id": twin})
    assert await jobs.same_work_waits(db, job_id) is True
    await jobs.enqueue(db, asked_again, idempotency_key="again", run="first", twin="other")
    assert await jobs.same_work_waits(db, job_id) is False


async def test_a_failed_run_is_kept_when_the_waiting_job_would_do_something_else(
    db: AsyncSession,
) -> None:
    job_id = await jobs.enqueue(db, asked_again, idempotency_key="again", run="first", twin="other")
    await db.commit()

    await worker.run(wait=False)

    assert [(job.args["run"], job.status) for job in await _jobs(db)] == [
        ("first", "failed"),
        ("other", "todo"),
    ]
    [failed] = await overview.failed_jobs(db)
    assert (failed.id, failed.error) == (job_id, "RuntimeError: try again later")


async def test_a_sweeper_enqueues_stale_work_in_its_own_committed_session(
    db: AsyncSession,
) -> None:
    await sweep.func()
    await sweep.func()

    [job] = await _jobs(db)
    assert (job.task_name, job.queueing_lock, job.args) == (
        "test.record",
        "swept",
        {"source": "sweeper"},
    )


async def test_a_stalled_job_with_a_twin_waiting_does_not_stop_the_others(
    db: AsyncSession,
) -> None:
    await jobs.enqueue(db, record, idempotency_key="same", run="stalled")
    await jobs.enqueue(db, record, idempotency_key="other", run="other")
    # Both were taken by a worker that is gone, then the work of one was asked again.
    await db.execute(
        text("UPDATE procrastinate_jobs SET status = 'doing' WHERE task_name = 'test.record'")
    )
    await jobs.enqueue(db, record, idempotency_key="same", run="twin")
    await db.commit()

    async with jobs.app.open_async():
        await tasks.recover_stalled.func()

    assert [(job.args["run"], job.status) for job in await _jobs(db)] == [
        ("stalled", "doing"),
        ("other", "todo"),
        ("twin", "todo"),
    ]
    await db.commit()

    # The twin has run: the stalled job takes its turn at the next sweep.
    await run_jobs()
    async with jobs.app.open_async():
        await tasks.recover_stalled.func()
    [left] = await _jobs(db)
    assert (left.args["run"], left.status) == ("stalled", "todo")
    await db.commit()
    await run_jobs()
    assert sorted(call["run"] for call in calls) == ["other", "stalled", "twin"]


async def test_workers_report_a_heartbeat(db: AsyncSession) -> None:
    assert await overview.workers(db) == []

    await db.execute(text("INSERT INTO procrastinate_workers DEFAULT VALUES"))
    await db.execute(
        text(
            "INSERT INTO procrastinate_workers (last_heartbeat) VALUES (now() - interval '1 hour')"
        )
    )
    await db.commit()

    [alive] = await overview.workers(db)
    assert alive.last_heartbeat is not None


async def test_extensions_register_tasks_through_the_registry(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def report(**kwargs) -> None:
        calls.append({"report": kwargs})

    monkeypatch.setattr(registry, "tasks", [])
    monkeypatch.setattr(jobs, "_tasks_loaded", False)
    registry.add_task(report, name="acme.report", retries=0)
    try:
        await jobs.enqueue(db, "acme.report", period="2026-11")
        await db.commit()
        await worker.run(wait=False)
    finally:
        jobs.app.tasks.pop("acme.report", None)

    assert calls == [{"report": {"period": "2026-11"}}]


def test_task_names_are_unique() -> None:
    with pytest.raises(ValueError, match="already declared"):
        jobs.task("test.record")(record.func)


def test_worker_command(monkeypatch: pytest.MonkeyPatch) -> None:
    received = {}

    async def fake_run(**kwargs) -> None:
        received.update(kwargs)

    monkeypatch.setattr(worker, "run", fake_run)

    assert cli.main(["worker", "--concurrency", "2", "--queue", "default"]) == 0
    assert received == {"concurrency": 2, "queues": ["default"]}
