"""Removing a sample workspace while the jobs its content enqueued are still running."""

import asyncio
import uuid

import pytest
from psycopg.errors import DeadlockDetected
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.sample import service, tasks

from .conftest import Api
from .search_support import install_embeddings, run_jobs


async def loaded(api: Api, db: AsyncSession) -> tuple[Api, str]:
    """An owner and their sample with its content written: what the content enqueued
    (embeddings, mirrors) is still to run."""
    owner = await api.setup()
    created = await owner.client.post("/sample-workspace", json={})
    assert created.status_code == 202, created.text
    workspace_id = created.json()["sample"]["workspace_id"]
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), {"task": service.FILL_TASK}
    )
    await db.commit()
    await tasks.fill.func(workspace_id=workspace_id)
    return owner, workspace_id


@pytest.mark.parametrize("delay", [0.05, 1.0])
async def test_a_sample_is_removed_while_its_jobs_are_running(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, delay: float
) -> None:
    install_embeddings(monkeypatch)
    owner, workspace_id = await loaded(api, db)

    working = asyncio.create_task(run_jobs())
    await asyncio.sleep(delay)
    removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")
    await working
    assert removed.status_code == 204, removed.text
    await run_jobs()
    assert (await owner.client.get("/sample-workspace")).json()["sample"] is None


@pytest.mark.parametrize(("lost", "expected"), [(1, 204), (2, 204), (3, 409)])
async def test_a_removal_that_loses_a_deadlock_is_tried_again(
    api: Api,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    lost: int,
    expected: int,
) -> None:
    install_embeddings(monkeypatch)
    owner, workspace_id = await loaded(api, db)
    await run_jobs()
    remove = service.remove_sample_workspace
    calls = []

    async def losing(session: AsyncSession, removed_id: uuid.UUID) -> None:
        calls.append(removed_id)
        if len(calls) <= lost:
            # As Postgres aborts the side it picks: after part of the work was done.
            await session.execute(
                text("DELETE FROM projects WHERE workspace_id = :id"), {"id": removed_id}
            )
            raise OperationalError("DELETE", {}, DeadlockDetected("deadlock detected"))
        await remove(session, removed_id)

    monkeypatch.setattr(service, "remove_sample_workspace", losing)
    removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")

    assert removed.status_code == expected, removed.text
    listed = {w["id"] for w in (await owner.client.get("/workspaces")).json()}
    if expected == 204:
        assert workspace_id not in listed
    else:
        assert removed.json()["code"] == "sample.busy"
        # Nothing of the attempts was kept: the sample is whole and can be removed again.
        assert workspace_id in listed
        projects = await db.scalar(
            text("SELECT count(*) FROM projects WHERE workspace_id = :id"), {"id": workspace_id}
        )
        assert projects > 0
