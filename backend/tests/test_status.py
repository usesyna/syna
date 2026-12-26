"""The status page of the instance admin."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna import status as status_sections
from syna.config import get_settings
from syna.jobs import worker

from .conftest import Api, World


@jobs.task("test.status_failure", retries=0)
async def failing(**asked: str) -> None:
    raise ValueError("the remote service said no")


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    monkeypatch.setattr(status_sections, "_sections", {})


async def test_status_of_a_quiet_instance(world: World) -> None:
    response = await world.owner.client.get("/instance/status")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["worker"] == {"running": False, "workers": []}
    assert body["queue"] == []
    assert body["failed_jobs"] == []
    assert body["migrations"]["up_to_date"] is True
    assert body["migrations"]["current"] == body["migrations"]["expected"]
    assert body["storage"]["attachments"] == 0
    assert body["sections"] == {}


async def test_storage_lists_company_workspaces_before_personal_ones_and_says_which(
    world: World,
) -> None:
    response = await world.owner.client.get("/instance/status")
    assert response.status_code == 200, response.text
    listed = [(w["workspace_id"], w["kind"]) for w in response.json()["storage"]["workspaces"]]
    kinds = [kind for _, kind in listed]
    assert (world.acme, "company") in listed
    assert "personal" in kinds
    assert kinds == sorted(kinds)


async def test_status_is_for_instance_admins_only(world: World) -> None:
    assert (await world.admin.client.get("/instance/status")).status_code == 403
    assert (await world.admin.client.post("/instance/status/jobs/1/retry")).status_code == 403


async def test_workers_queue_and_failed_jobs_with_retry(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The worker defers the periodic tasks due at the moment it starts (a sweeper
    # every five minutes): without them, the queue holds only what the test adds.
    jobs.load_tasks()
    monkeypatch.setattr(jobs.app.periodic_registry, "periodic_tasks", {})
    job_id = await jobs.enqueue(db, failing)
    await db.commit()
    await worker.run(wait=False)
    await db.execute(text("INSERT INTO procrastinate_workers DEFAULT VALUES"))
    await db.commit()

    body = (await world.owner.client.get("/instance/status")).json()

    assert body["worker"]["running"] is True
    assert body["queue"] == [
        {
            "task_name": "test.status_failure",
            "queue": "default",
            "waiting": 0,
            "running": 0,
            "failed": 1,
        }
    ]
    [failed] = body["failed_jobs"]
    assert (failed["id"], failed["error"]) == (job_id, "ValueError: the remote service said no")

    retried = await world.owner.client.post(f"/instance/status/jobs/{job_id}/retry")
    assert retried.status_code == 204
    again = await world.owner.client.post(f"/instance/status/jobs/{job_id}/retry")
    assert again.status_code == 404
    body = (await world.owner.client.get("/instance/status")).json()
    assert body["failed_jobs"] == []
    assert body["queue"][0]["waiting"] == 1
    [event] = await api.audit(world.owner, action="job.retry")
    assert event["target_id"] == str(job_id)


async def test_retrying_a_failed_job_whose_work_waits_already_drops_the_entry(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs.load_tasks()
    monkeypatch.setattr(jobs.app.periodic_registry, "periodic_tasks", {})
    job_id = await jobs.enqueue(db, failing, idempotency_key="same")
    await db.commit()
    await worker.run(wait=False)
    twin_id = await jobs.enqueue(db, failing, idempotency_key="same")
    await db.commit()

    retried = await world.owner.client.post(f"/instance/status/jobs/{job_id}/retry")

    assert retried.status_code == 409, retried.text
    assert retried.json()["code"] == "job.already_queued"
    body = (await world.owner.client.get("/instance/status")).json()
    assert body["failed_jobs"] == []
    assert [(q["waiting"], q["failed"]) for q in body["queue"]] == [(1, 0)]
    assert list(await db.scalars(text("SELECT id FROM procrastinate_jobs"))) == [twin_id]
    [event] = await api.audit(world.owner, action="job.retry")
    assert event["target_id"] == str(job_id)


async def test_retrying_a_failed_job_keeps_it_when_the_waiting_one_would_do_something_else(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs.load_tasks()
    monkeypatch.setattr(jobs.app.periodic_registry, "periodic_tasks", {})
    job_id = await jobs.enqueue(db, failing, idempotency_key="same", asked="by hand")
    await db.commit()
    await worker.run(wait=False)
    await jobs.enqueue(db, failing, idempotency_key="same", asked="by itself")
    await db.commit()

    retried = await world.owner.client.post(f"/instance/status/jobs/{job_id}/retry")

    assert retried.status_code == 409, retried.text
    assert retried.json()["code"] == "job.blocked"
    body = (await world.owner.client.get("/instance/status")).json()
    assert [job["id"] for job in body["failed_jobs"]] == [job_id]
    assert [(q["waiting"], q["failed"]) for q in body["queue"]] == [(1, 1)]
    assert await api.audit(world.owner, action="job.retry") == []


async def test_other_domains_add_sections(world: World) -> None:
    async def backlog(session: AsyncSession) -> dict:
        return {"pending": await session.scalar(text("SELECT 3"))}

    async def broken(session: AsyncSession) -> dict:
        await session.execute(text("SELECT * FROM missing_table"))
        return {}

    status_sections.register_section("embedding_backlog", backlog)
    status_sections.register_section("broken", broken)

    response = await world.owner.client.get("/instance/status")

    assert response.status_code == 200
    sections = response.json()["sections"]
    assert sections["embedding_backlog"] == {"pending": 3}
    assert "error" in sections["broken"]
