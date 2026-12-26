"""What everybody reaches, worked out a second time after each test (``_clean_state``).

First from what was given to what is saved, by ``syna.workspaces.access_check``; then from
what is saved to what ``syna.permissions`` reads, with the rules written out here again."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.workspaces import access_check
from syna.workspaces.models import Project, ProjectMember, Workspace, WorkspaceMember


async def verify(session: AsyncSession) -> None:
    active = set(await session.scalars(select(User.id).where(User.is_active)))
    now = await session.scalar(select(func.now()))
    workspaces = select(Workspace.id, Workspace.trashed_at).where(
        # One person alone reaches everything.
        Workspace.id.in_(
            select(WorkspaceMember.workspace_id)
            .group_by(WorkspaceMember.workspace_id)
            .having(func.count() > 1)
        )
    )
    for workspace_id, trashed_at in (await session.execute(workspaces)).all():
        assert await access_check.differences(session, workspace_id) == []
        reached = set()
        if trashed_at is None:
            reached = await _reached(session, workspace_id, active, now)
        overview = await session.execute(permissions.workspace_access_overview(workspace_id))
        assert {tuple(row)[:4] for row in overview} == reached


async def _reached(session: AsyncSession, workspace_id, active: set, now) -> set[tuple]:
    async def rows(model, *columns):
        found = select(*columns).where(model.workspace_id == workspace_id)
        return (await session.execute(found)).all()

    member, added = WorkspaceMember, ProjectMember
    projects = await rows(Project, Project.id, Project.visibility, Project.trashed_at)
    there = {
        (user_id, project_id): (role, end)
        for user_id, project_id, role, end in await rows(
            added, added.user_id, added.project_id, added.role, added.valid_until
        )
    }
    found = set()
    for user_id, role, clearance, status, everything, end in await rows(
        member,
        member.user_id,
        member.role,
        member.clearance_rank,
        member.status,
        member.all_projects,
        member.valid_until,
    ):
        if user_id not in active or status != "active" or role == "guest":
            continue
        if end is not None and end <= now:
            continue
        ended = any(
            own_end is not None and own_end <= now
            for (person, _), (_, own_end) in there.items()
            if person == user_id
        )
        if ended and not everything and role not in ("owner", "admin"):
            continue
        for project_id, visibility, trashed_at in projects:
            if trashed_at is not None:
                continue
            if role in ("owner", "admin"):
                rank = permissions.UNLIMITED_CLEARANCE if role == "owner" else clearance
                found.add((user_id, project_id, role, rank))
                continue
            own_role, own_end = there.get((user_id, project_id), (None, None))
            if own_end is not None and own_end <= now:
                continue
            if (user_id, project_id) in there or (visibility == "workspace" and everything):
                found.add((user_id, project_id, own_role or role, clearance))
    return found
