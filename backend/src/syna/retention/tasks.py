import uuid

from syna import jobs
from syna.db import SessionLocal
from syna.retention import copies, run


@jobs.periodic("retention.nightly", cron="7 2 * * *")
async def nightly() -> None:
    async with SessionLocal() as session:
        await copies.forget(session)
        await session.commit()
        for workspace_id in await run.workspaces(session):
            await jobs.enqueue(
                session,
                "retention.delete",
                workspace_id=workspace_id,
                idempotency_key=f"retention:{workspace_id}",
            )
        await session.commit()


@jobs.task("retention.delete", retries=0)
async def delete(workspace_id: str) -> None:
    # What a run that stops leaves behind goes with the one of the next night.
    await run.run(uuid.UUID(workspace_id))
