"""Changes of what people reach in a workspace."""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.workspaces.models import WorkspaceMember


async def announce(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> None:
    """Say, once and last, that the access of these people is as it will be committed: what
    checks who reads what (``syna.pages.new_readers``) sees no step between."""
    await session.flush()
    await events.emit(
        session,
        "access.settled",
        workspace_id=workspace_id,
        payload={"access_user_ids": sorted(user_ids)},
        audit=False,
    )


async def _on_reactivate(session: AsyncSession, event: events.Event) -> None:
    """An account that is on again reaches what it did, in every workspace it is in."""
    user_id = uuid.UUID(str(event.target_id))
    for workspace_id in await session.scalars(
        select(WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == user_id)
        .order_by(WorkspaceMember.workspace_id)
    ):
        await announce(session, workspace_id, [user_id])


events.subscribe(_on_reactivate, actions=["user.reactivate"])
