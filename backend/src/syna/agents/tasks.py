"""The runs of agents, their schedule and the sweeper of runs left behind."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.agents import log, runner, triggers  # noqa: F401 (log subscribes to purges)
from syna.agents.models import AgentRun
from syna.db import SessionLocal


@jobs.task(triggers.RUN_TASK, retries=0)
async def run_agent(*, run_id: str) -> None:
    """Do a waiting run once, then have the next one of the agent start."""
    async with SessionLocal() as session:
        claimed = await triggers.claim(session, uuid.UUID(run_id))
    if claimed is None:
        return
    await runner.execute(claimed)
    async with SessionLocal() as session:
        agent_id = await session.scalar(select(AgentRun.agent_id).where(AgentRun.id == claimed))
    if agent_id is not None:
        await triggers.start_next(agent_id)


@jobs.periodic("agents.queue_due", cron="* * * * *")
async def queue_due() -> None:
    async with SessionLocal() as session:
        await triggers.queue_due(session)
        await session.commit()


@jobs.sweeper("agents.sweep_runs")
async def sweep_runs(session: AsyncSession) -> int:
    return await triggers.sweep(session)
