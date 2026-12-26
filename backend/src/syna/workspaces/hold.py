"""Legal hold: while it is on, nothing of a workspace is deleted for good.

What goes to the trash still goes there, and comes back; it stays until the hold ends. Asking
to delete something for good is refused, and the jobs that empty the trash or delete old
messages leave the workspace alone.
"""

import uuid

from fastapi import status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.errors import ApiError
from syna.workspaces.models import Workspace


def held():
    """The workspaces on hold, as a subquery of their ids."""
    return select(Workspace.id).where(Workspace.settings["legal_hold"].as_boolean().is_(True))


def not_held(workspace_id):
    """The condition of what may be deleted for good, by its column of the workspace."""
    # An alias: what is deleted may be the workspace itself.
    workspace = aliased(Workspace)
    return ~exists().where(
        workspace.id == workspace_id, workspace.settings["legal_hold"].as_boolean().is_(True)
    )


async def is_held(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    return bool(await session.scalar(held().where(Workspace.id == workspace_id)))


async def ensure_not_held(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    if await is_held(session, workspace_id):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "workspace.held",
            "This workspace is on legal hold: nothing can be deleted for good",
        )
