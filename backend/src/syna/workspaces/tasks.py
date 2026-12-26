"""Expiry and recovery of workspace and project deletion, and upkeep of who has access."""

import logging
import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs
from syna.db import SessionLocal
from syna.workspaces import access, access_check, end_notices, trash
from syna.workspaces.models import Workspace

logger = logging.getLogger(__name__)


@jobs.task("workspaces.purge_trash")
async def purge_trash(kind: trash.TrashKind, target_id: str) -> None:
    async with SessionLocal() as session:
        await trash.purge(session, kind, uuid.UUID(target_id))
        await session.commit()


@jobs.sweeper("workspaces.sweep_trash")
async def sweep_trash(session: AsyncSession) -> int:
    return await trash.sweep(session)


@jobs.periodic("workspaces.end_access", cron="* * * * *")
async def end_access() -> None:
    """What came to its end gives nothing already: here what is left is worked out."""
    after = None
    while True:
        async with SessionLocal() as session:
            due = await access.expired(session, after)
        if not due:
            return
        after = due[-1]
        people: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for workspace_id, user_id in due:
            people[workspace_id].append(user_id)
        for workspace_id, user_ids in people.items():
            await _end(workspace_id, user_ids)


async def _end(workspace_id: uuid.UUID, user_ids: list[uuid.UUID]) -> None:
    try:
        async with SessionLocal() as session:
            await access.end(session, workspace_id, user_ids)
            await session.commit()
    except Exception:
        # Tried again in a minute. Nobody else waits for whom it does not work out.
        logger.exception("Could not end the access of %s people in %s", len(user_ids), workspace_id)
        if len(user_ids) > 1:
            for user_id in user_ids:
                await _end(workspace_id, [user_id])


@jobs.periodic("workspaces.tell_ends", cron="*/10 * * * *")
async def tell_ends() -> None:
    async with SessionLocal() as session:
        await end_notices.tell(session)
        await session.commit()


@jobs.periodic("workspaces.check_access", cron="20 3 * * *")
async def check_access() -> None:
    async with SessionLocal() as session:
        workspace_ids = list(await session.scalars(select(Workspace.id).order_by(Workspace.id)))
    for workspace_id in workspace_ids:
        try:
            async with SessionLocal() as session:
                await access_check.check(session, workspace_id)
                await session.commit()
        except Exception:
            # The others are checked all the same.
            logger.exception("Checking the access of workspace %s failed", workspace_id)
