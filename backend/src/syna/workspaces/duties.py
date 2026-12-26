"""What who looks after the people (``Duty.PEOPLE``) may do without being an admin.

They invite people, suspend them, choose whether each reads or writes, their clearance and who
is in the groups. Never beyond what they have themselves, and never on owners, admins, others
with a duty or themselves: a second address of their own would otherwise open what they do not
see. Groups that open a private project, raise a clearance or allow what they may not do
themselves take an owner's word (``Group.people_duty_adds``).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.db import matches_ids
from syna.errors import ApiError
from syna.permissions import Principal, ProjectAccess, WorkspaceAccess
from syna.workspaces.models import (
    Action,
    Group,
    GroupProject,
    MembershipStatus,
    Project,
    ProjectVisibility,
    Role,
    Workspace,
    WorkspaceMember,
)

# The roles they give, and those of the people they look after.
ROLES = (Role.EDITOR, Role.VIEWER)


def refused(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_403_FORBIDDEN, code, detail, params=params or None)


def _more_than_own() -> ApiError:
    return refused("duty.more_than_own", "You cannot give more than what you have yourself")


async def _own(session: AsyncSession, actor: WorkspaceAccess) -> dict[uuid.UUID, ProjectAccess]:
    """The projects they reach. The check of the credential was made for ``actor``."""
    principal = Principal(user_id=actor.user_id, two_step_verified=True)
    found = await permissions.list_project_access(
        session, principal, workspace_id=actor.workspace_id
    )
    return {access.project_id: access for access in found}


async def own_projects(session: AsyncSession, actor: WorkspaceAccess) -> set[uuid.UUID]:
    return set(await _own(session, actor))


def ensure_role(actor: WorkspaceAccess, role: Role) -> None:
    if role not in ROLES:
        raise refused("duty.people_role", "Only an owner makes someone an admin")
    if not actor.role.at_least(role):
        raise _more_than_own()


def ensure_not_protected(actor: WorkspaceAccess, member: WorkspaceMember) -> None:
    if (
        member.user_id == actor.user_id
        or bool(member.duties)
        or member.role in (Role.OWNER, Role.ADMIN)
        or member.given_role in (Role.OWNER, Role.ADMIN)
    ):
        raise refused(
            "duty.protected_person",
            "Owners, admins, whoever has a duty and yourself are changed by an owner or an admin",
        )


def ensure_may_change(
    actor: WorkspaceAccess,
    member: WorkspaceMember,
    *,
    role: Role | None,
    clearance_rank: int | None,
    status: MembershipStatus | None,
) -> None:
    ensure_not_protected(actor, member)
    if member.role is Role.GUEST and (
        role is not None or clearance_rank is not None or status is MembershipStatus.ACTIVE
    ):
        raise refused("duty.people_only", "Of a guest, you may only end the access")
    if role is not None:
        ensure_role(actor, role)


@dataclass(frozen=True, slots=True)
class Reached:
    """What a person reaches at a time."""

    role: Role | None
    clearance_rank: int
    projects: dict[uuid.UUID, Role]


async def reach(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> Reached:
    whole = (
        await session.execute(
            select(WorkspaceMember.role, WorkspaceMember.clearance_rank).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user_id,
                permissions.HAS_ACCESS,
            )
        )
    ).one_or_none()
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    projects = await session.execute(
        select(overview.c.project_id, overview.c.role).where(overview.c.user_id == user_id)
    )
    return Reached(
        whole.role if whole else None, whole.clearance_rank if whole else -1, dict(projects.all())
    )


async def ensure_gained_within(
    session: AsyncSession, actor: WorkspaceAccess, user_id: uuid.UUID, before: Reached
) -> None:
    """Nothing the person reaches since ``before`` is more than what the caller does."""
    after = await reach(session, actor.workspace_id, user_id)
    higher = after.clearance_rank > before.clearance_rank
    gained = {
        project_id: role
        for project_id, role in after.projects.items()
        if higher
        or project_id not in before.projects
        or not before.projects[project_id].at_least(role)
    }
    own = await _own(session, actor)
    if (higher and after.clearance_rank > actor.clearance_rank) or any(
        project_id not in own or not own[project_id].role.at_least(role)
        for project_id, role in gained.items()
    ):
        raise _more_than_own()


async def ensure_projects(
    session: AsyncSession,
    actor: WorkspaceAccess,
    roles: dict[uuid.UUID, Role],
    *,
    all_projects: bool,
) -> None:
    """The projects of an invitation: open ones up to the role they have there, private ones
    only where they administer the project, as adding somebody there takes."""
    own = await _own(session, actor)
    private = set(
        await session.scalars(
            select(Project.id).where(
                matches_ids(Project.id, roles.keys()),
                Project.visibility == ProjectVisibility.PRIVATE,
            )
        )
    )
    for project_id, role in roles.items():
        mine = own.get(project_id)
        if (
            mine is None
            or not mine.role.at_least(role)
            or (project_id in private and not mine.role.at_least(Role.ADMIN))
        ):
            raise _more_than_own()
    if all_projects and not await session.scalar(
        select(WorkspaceMember.all_projects).where(
            WorkspaceMember.workspace_id == actor.workspace_id,
            WorkspaceMember.user_id == actor.user_id,
        )
    ):
        raise _more_than_own()


async def groups_to_add_to(
    session: AsyncSession, actor: WorkspaceAccess, group_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of these groups, those they may add people to."""
    groups = await session.scalars(
        select(Group).where(
            Group.workspace_id == actor.workspace_id, matches_ids(Group.id, group_ids)
        )
    )
    groups = groups.all()
    own = await _own(session, actor)
    private = {}
    opens: dict[uuid.UUID, dict[uuid.UUID, Role]] = {group.id: {} for group in groups}
    for group_id, project_id, role, visibility in await session.execute(
        select(
            GroupProject.group_id, GroupProject.project_id, GroupProject.role, Project.visibility
        )
        .join(Project, Project.id == GroupProject.project_id)
        .where(matches_ids(GroupProject.group_id, opens.keys()))
    ):
        opens[group_id][project_id] = role
        private[project_id] = visibility is ProjectVisibility.PRIVATE
    workspace = await session.get_one(Workspace, actor.workspace_id)
    allowed: dict[uuid.UUID, bool] = {}
    for action, listed in (workspace.settings.get("allowed_groups") or {}).items():
        if listed:
            may = await permissions.is_allowed(session, actor, Action(action))
            for group_id in map(uuid.UUID, listed):
                allowed[group_id] = allowed.get(group_id, True) and may
    return {
        group.id
        for group in groups
        if group.people_duty_adds
        or (
            group.clearance_rank is None
            and (group.role is None or actor.role.at_least(group.role))
            and allowed.get(group.id, True)
            and all(
                not private[project_id]
                and project_id in own
                and own[project_id].role.at_least(role)
                for project_id, role in opens[group.id].items()
            )
        )
    }


def needs_an_owner() -> ApiError:
    return refused(
        "duty.group_needs_owner",
        "This group opens more than you may give: an owner can let you add people to it",
    )


def needs_an_admin() -> ApiError:
    return refused("duty.needs_admin", "Only an owner or an admin can do this")
