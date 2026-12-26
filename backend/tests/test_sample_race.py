"""Removing a sample workspace while the jobs its content enqueued are still running."""

import asyncio
import uuid

import pytest
from psycopg.errors import DeadlockDetected
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import engine as rule_engine
from syna.automations import tasks as rule_tasks
from syna.automations.models import AutomationRule
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.messaging import mirror as message_mirror
from syna.messaging import tasks as messaging_tasks
from syna.messaging import unread
from syna.messaging.models import Conversation
from syna.pages import mirror as page_mirror
from syna.pages import tasks as page_tasks
from syna.pages.models import Page
from syna.sample import service, tasks
from syna.whiteboards import service as whiteboards
from syna.whiteboards import tasks as whiteboard_tasks
from syna.whiteboards.models import MirrorState, Whiteboard
from syna.workspaces.models import Project, Workspace

from .conftest import Api, wait_until_blocked
from .messaging import create_channel, post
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


async def test_a_page_mirrored_while_its_sample_is_removed_does_not_deadlock(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job holds its page and is about to refresh the mirror when the removal starts:
    the removal waits for the job instead of deleting the mirror under it."""
    _, workspace_id = await loaded(api, db)
    page_id = await db.scalar(
        select(Page.id)
        .join(Project, Project.id == Page.project_id)
        .where(Project.workspace_id == uuid.UUID(workspace_id))
        .limit(1)
    )
    await db.rollback()
    assert page_id is not None
    holding, go_on = asyncio.Event(), asyncio.Event()
    mirror_now = page_mirror._mirror

    async def held(session: AsyncSession, page, writer) -> None:
        holding.set()
        await go_on.wait()
        await mirror_now(session, page, writer)

    monkeypatch.setattr(page_mirror, "_mirror", held)
    job = asyncio.create_task(page_tasks.sync_memory.func(page_id=str(page_id)))
    await asyncio.wait_for(holding.wait(), 5)

    async def remove() -> None:
        async with SessionLocal() as session:
            await service.remove_sample_workspace(session, uuid.UUID(workspace_id))
            await session.commit()

    removal = asyncio.create_task(remove())
    await wait_until_blocked(removal)
    go_on.set()
    await job
    await removal
    assert await db.get(Workspace, uuid.UUID(workspace_id)) is None


async def removed_while_held(
    workspace_id: str, monkeypatch: pytest.MonkeyPatch, module: object, name: str, job
) -> None:
    """Run ``job`` until it calls ``module.name`` (it holds its content rows then), remove
    the sample meanwhile, then let the job go on: both must finish."""
    holding, go_on = asyncio.Event(), asyncio.Event()
    original = getattr(module, name)

    async def held(*args, **kwargs):
        holding.set()
        await go_on.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(module, name, held)
    running = asyncio.create_task(job)
    await asyncio.wait_for(holding.wait(), 5)

    async def remove() -> None:
        async with SessionLocal() as session:
            await service.remove_sample_workspace(session, uuid.UUID(workspace_id))
            await session.commit()

    removal = asyncio.create_task(remove())
    await wait_until_blocked(removal)
    go_on.set()
    await running
    await removal


async def test_a_whiteboard_mirrored_while_its_sample_is_removed_does_not_deadlock(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, workspace_id = await loaded(api, db)
    board_id = await db.scalar(
        select(Whiteboard.id).where(Whiteboard.workspace_id == uuid.UUID(workspace_id)).limit(1)
    )
    assert board_id is not None
    await db.execute(
        update(Whiteboard).where(Whiteboard.id == board_id).values(mirror_state=MirrorState.PENDING)
    )
    await db.commit()

    job = whiteboard_tasks.mirror.func(whiteboard_id=str(board_id))
    await removed_while_held(workspace_id, monkeypatch, whiteboards, "_mirror", job)
    assert await db.get(Workspace, uuid.UUID(workspace_id)) is None


@pytest.mark.parametrize("rebuild", [False, True])
async def test_a_conversation_mirrored_while_its_sample_is_removed_does_not_deadlock(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, rebuild: bool
) -> None:
    owner, workspace_id = await loaded(api, db)
    project_id = await db.scalar(
        select(Project.id).where(
            Project.workspace_id == uuid.UUID(workspace_id), Project.is_default
        )
    )
    await db.rollback()
    # A channel and a message of the owner: nothing the removal changes before the content
    # (the accounts of the sample's people) is held by the job.
    channel = await create_channel(owner, str(project_id), "race")
    await post(owner, channel, "Written just before the removal")
    conversation_id = uuid.UUID(channel["id"])
    job = messaging_tasks.sync_memory.func(conversation_id=str(conversation_id))
    if rebuild:
        # Items to remove: what the rebuild starts with.
        await job
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(memory_rebuild_requested_at=func.now())
        )
        await db.commit()
        job = messaging_tasks.sync_memory.func(conversation_id=str(conversation_id))
        module, name = memory, "purge_connection_items"
    else:
        module, name = message_mirror, "_placement"

    await removed_while_held(workspace_id, monkeypatch, module, name, job)
    assert await db.get(Workspace, uuid.UUID(workspace_id)) is None


async def test_a_rule_run_while_its_sample_is_removed_ends_quietly(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run is between its transactions (claimed, about to act) when the removal
    starts: the removal waits for the run's hold on the workspace, and both end without
    failing."""
    _, workspace_id = await loaded(api, db)
    rule_id = await db.scalar(
        select(AutomationRule.id).where(
            AutomationRule.workspace_id == uuid.UUID(workspace_id),
            AutomationRule.name == "Weekly launch digest",
        )
    )
    assert rule_id is not None
    enabled = update(AutomationRule).where(AutomationRule.id == rule_id).values(enabled=True)
    await db.execute(enabled)
    await db.commit()
    holding, go_on = asyncio.Event(), asyncio.Event()
    context = rule_engine._context

    async def held(*args, **kwargs):
        holding.set()
        await go_on.wait()
        return await context(*args, **kwargs)

    monkeypatch.setattr(rule_engine, "_context", held)
    job = asyncio.create_task(
        rule_tasks.run_rule.func(rule_id=str(rule_id), trigger="schedule", key="race")
    )
    await asyncio.wait_for(holding.wait(), 5)

    async def remove() -> None:
        async with SessionLocal() as session:
            await service.remove_sample_workspace(session, uuid.UUID(workspace_id))
            await session.commit()

    removing = asyncio.create_task(remove())
    go_on.set()
    await asyncio.wait_for(job, 10)
    await asyncio.wait_for(removing, 10)
    assert await db.get(Workspace, uuid.UUID(workspace_id)) is None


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


async def test_unread_counts_of_a_sample_removed_meanwhile_are_not_sent(
    api: Api, db: AsyncSession
) -> None:
    """The job that sends the unread counts runs while the removal is not committed yet: it
    waits for it and sends nothing, instead of failing on a workspace that is gone."""
    _, workspace_id = await loaded(api, db)
    conversation_ids = list(
        await db.scalars(
            select(Conversation.id).where(Conversation.workspace_id == uuid.UUID(workspace_id))
        )
    )
    await db.rollback()
    assert conversation_ids

    async def job() -> int:
        async with SessionLocal() as session:
            sent = [await unread.publish(session, each) for each in conversation_ids]
            await session.commit()
        return sum(sent)

    async with SessionLocal() as removing:
        await service.remove_sample_workspace(removing, uuid.UUID(workspace_id))
        sending = asyncio.create_task(job())
        await wait_until_blocked(sending)
        assert not sending.done()
        await removing.commit()

    assert await sending == 0
