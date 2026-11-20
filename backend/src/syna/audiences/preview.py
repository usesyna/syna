"""Who will read content placed somewhere, counted for an audience preview.

The readers are computed like every read is (``permissions.workspace_access_overview``):
for the target of a connection before it is widened, and for what Ask Syna proposes to
write. Only counts leave this module, never who.
"""

import uuid
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.permissions import Role
from syna.workspaces.models import ConfidentialityLevel, WorkspaceMember

__all__ = ["Readers", "people_readers", "project_readers"]


@dataclass(frozen=True, slots=True)
class Readers:
    """How many people read, by role and by clearance."""

    total: int
    by_role: dict[str, int]
    # (clearance rank, level name, count); the rank is None for owners (unlimited).
    by_clearance: list[tuple[int | None, str, int]]
    top_level_rank: int
    top_level_name: str
    # How many of the people considered, whatever the level, read the top level.
    restricted_total: int


async def project_readers(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    *,
    among: Collection[uuid.UUID] | None = None,
) -> Readers:
    """Who reads content of the project at the level; only people of ``among`` when given."""
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    rows = (
        await session.execute(
            select(overview.c.user_id, overview.c.role, overview.c.clearance_rank).where(
                overview.c.project_id == project_id
            )
        )
    ).all()
    if among is not None:
        rows = [row for row in rows if row.user_id in among]
    return await _counted(
        session, workspace_id, [(row.role, row.clearance_rank) for row in rows], level_rank
    )


async def people_readers(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
) -> Readers:
    """Counts for people already known to read (the readers of a conversation): their role
    in the project when there is one and they reach it, otherwise in the workspace, guests
    included."""
    grants: dict[uuid.UUID, tuple[Role, int]] = {}
    if project_id is not None and user_ids:
        overview = permissions.workspace_access_overview(workspace_id).subquery()
        rows = await session.execute(
            select(overview.c.user_id, overview.c.role, overview.c.clearance_rank).where(
                overview.c.project_id == project_id, overview.c.user_id.in_(list(user_ids))
            )
        )
        grants = {row.user_id: (row.role, row.clearance_rank) for row in rows}
    rest = set(user_ids) - grants.keys()
    if rest:
        rows = await session.execute(
            select(
                WorkspaceMember.user_id, WorkspaceMember.role, WorkspaceMember.clearance_rank
            ).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id.in_(rest))
        )
        for row in rows:
            unlimited = row.role == Role.OWNER
            clearance = permissions.UNLIMITED_CLEARANCE if unlimited else row.clearance_rank
            grants[row.user_id] = (row.role, clearance)
    return await _counted(session, workspace_id, list(grants.values()), None)


async def _counted(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    rows: Sequence[tuple[Role, int]],
    level_rank: int | None,
) -> Readers:
    """Count the people of ``rows`` (role, clearance) cleared for ``level_rank`` (all: None)."""
    names = dict(
        (
            await session.execute(
                select(ConfidentialityLevel.rank, ConfidentialityLevel.name).where(
                    ConfidentialityLevel.workspace_id == workspace_id
                )
            )
        ).all()
    )
    top = max(names)
    readers = [row for row in rows if level_rank is None or row[1] >= level_rank]
    counted = Counter(Role(role) for role, _ in readers)
    # From owner to guest, whatever order the rows came in.
    by_role = {str(role): counted[role] for role in Role if counted[role]}
    by_clearance = Counter(
        None if clearance == permissions.UNLIMITED_CLEARANCE else clearance
        for _, clearance in readers
    )
    return Readers(
        total=len(readers),
        by_role=by_role,
        by_clearance=[
            (rank, names.get(rank, "Unlimited") if rank is not None else "Unlimited", count)
            for rank, count in sorted(
                by_clearance.items(), key=lambda entry: (entry[0] is None, entry[0] or 0)
            )
        ],
        top_level_rank=top,
        top_level_name=names[top],
        restricted_total=sum(1 for _, clearance in rows if clearance >= top),
    )
