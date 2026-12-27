"""What who looks after the people (``Duty.PEOPLE``) may do without being an admin.

They invite people, suspend them, choose whether each reads or writes, their clearance and who
is in the groups. Never beyond what they have themselves, and never on owners, admins, others
with a duty or themselves: a second address of their own would otherwise open what they do not
see. Groups that open a private project, raise a clearance or allow what they may not do
themselves take an owner's word (``Group.people_duty_adds``).
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from fastapi import status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.db import matches_ids
from syna.errors import ApiError
from syna.permissions import Principal, ProjectAccess, WorkspaceAccess
from syna.workspaces import access
from syna.workspaces.models import (
    Group,
    GroupMember,
    GroupProject,
    MembershipStatus,
    Project,
    ProjectMember,
    ProjectVisibility,
    Role,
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


def _exceeds(own: Mapping[uuid.UUID, ProjectAccess], roles: Mapping[uuid.UUID, Role]) -> bool:
    """Whether a role in a project is more than what they have there. Everything they give is
    asked this: an invitation, a place in a group, a role."""
    return any(
        project_id not in own or not own[project_id].role.at_least(role)
        for project_id, role in roles.items()
    )


async def _open_projects(session: AsyncSession, workspace_id: uuid.UUID) -> set[uuid.UUID]:
    """Where a role in the workspace counts for whoever reaches every open project."""
    return set(
        await session.scalars(
            select(Project.id).where(
                Project.workspace_id == workspace_id,
                Project.visibility == ProjectVisibility.WORKSPACE,
                Project.trashed_at.is_(None),
            )
        )
    )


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
    session: AsyncSession, actor: WorkspaceAccess, gained: Mapping[uuid.UUID, Reached]
) -> None:
    """Nothing these people reach since what they reached (``gained``, by person) is more than
    what the caller does."""
    own = await _own(session, actor)
    for user_id, before in gained.items():
        after = await reach(session, actor.workspace_id, user_id)
        higher = after.clearance_rank > before.clearance_rank
        roles = {
            project_id: role
            for project_id, role in after.projects.items()
            if higher
            or project_id not in before.projects
            or not before.projects[project_id].at_least(role)
        }
        if (higher and after.clearance_rank > actor.clearance_rank) or _exceeds(own, roles):
            raise _more_than_own()


async def ensure_lasting_within(
    session: AsyncSession,
    actor: WorkspaceAccess,
    user_ids: Collection[uuid.UUID],
    *,
    role: Role | None,
    clearance_rank: int | None = None,
    by: uuid.UUID | None = None,
) -> None:
    """The role and the clearance these people are about to be given in the workspace, by hand
    or ``by`` a group, are no more than what the caller has in the projects they are in. Counted
    from what they have without an end: who has it until tomorrow would have it for longer."""
    lasting = and_(
        GroupMember.workspace_id == actor.workspace_id,
        matches_ids(GroupMember.user_id, user_ids),
        GroupMember.ends_at.is_(None),
        GroupMember.group_id.is_distinct_from(by),
    )
    roles: dict[uuid.UUID, list[Role]] = defaultdict(list)
    ranks: dict[uuid.UUID, list[int]] = defaultdict(list)
    for user_id, given, rank in await session.execute(
        select(GroupMember.user_id, Group.role, Group.clearance_rank)
        .join(Group, Group.id == GroupMember.group_id)
        .where(lasting)
    ):
        roles[user_id] += [given] if given else []
        ranks[user_id] += [] if rank is None else [rank]
    opened: dict[tuple[uuid.UUID, uuid.UUID], list[Role]] = defaultdict(list)
    for user_id, project_id, given in await session.execute(
        select(GroupMember.user_id, GroupProject.project_id, GroupProject.role)
        .join(GroupProject, GroupProject.group_id == GroupMember.group_id)
        .where(lasting)
    ):
        opened[user_id, project_id].append(given)
    by_hand: dict[uuid.UUID, dict[uuid.UUID, Role | None]] = defaultdict(dict)
    for user_id, project_id, given in await session.execute(
        select(ProjectMember.user_id, ProjectMember.project_id, ProjectMember.given_role)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.workspace_id == actor.workspace_id,
            matches_ids(ProjectMember.user_id, user_ids),
            ProjectMember.by_hand,
            access.not_ended(ProjectMember.ends_at),
            Project.trashed_at.is_(None),
        )
    ):
        by_hand[user_id][project_id] = given
    own = await _own(session, actor)
    everywhere = await _open_projects(session, actor.workspace_id)
    for member in await session.execute(
        select(
            WorkspaceMember.user_id,
            WorkspaceMember.given_role,
            WorkspaceMember.given_clearance_rank,
            WorkspaceMember.all_projects,
        ).where(
            WorkspaceMember.workspace_id == actor.workspace_id,
            matches_ids(WorkspaceMember.user_id, user_ids),
        )
    ):
        user_id, given = member.user_id, {}
        if clearance_rank is not None and clearance_rank > max(
            [member.given_clearance_rank, *ranks[user_id]]
        ):
            given = (await reach(session, actor.workspace_id, user_id)).projects
        if role and not any(one.at_least(role) for one in [member.given_role, *roles[user_id]]):
            # Where they have no role of their own the one in the workspace counts.
            places = {
                project_id for project_id, own_role in by_hand[user_id].items() if not own_role
            }
            if member.all_projects:
                places |= everywhere - by_hand[user_id].keys()
            given |= {
                project_id: role
                for project_id in places
                if not any(one.at_least(role) for one in opened[user_id, project_id])
            }
        if _exceeds(own, given):
            raise _more_than_own()


async def ensure_invitation(
    session: AsyncSession,
    actor: WorkspaceAccess,
    role: Role,
    projects: Mapping[uuid.UUID, Role | None],
    *,
    all_projects: bool,
    group_ids: Collection[uuid.UUID],
) -> None:
    """The projects of an invitation, also those it does not name: open ones up to the role they
    have there, private ones only where they administer the project, as adding somebody there
    takes. ``group_ids``: those they may add people to (:func:`groups_to_add_to`)."""
    # What an owner lets them give with a group is not asked of them.
    asked = await session.scalars(
        select(Group.id).where(matches_ids(Group.id, group_ids), ~Group.people_duty_adds)
    )
    role, roles = await access.foreseen(
        session,
        actor.workspace_id,
        role=role,
        projects=projects,
        all_projects=all_projects,
        group_ids=asked.all(),
    )
    if all_projects:
        everywhere = await _open_projects(session, actor.workspace_id)
        roles = {**dict.fromkeys(everywhere, role), **roles}
    own = await _own(session, actor)
    private = await session.scalars(
        select(Project.id).where(
            matches_ids(Project.id, projects.keys()),
            Project.visibility == ProjectVisibility.PRIVATE,
        )
    )
    if _exceeds(own, roles) or _exceeds(own, dict.fromkeys(private, Role.ADMIN)):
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
    everywhere = await _open_projects(session, actor.workspace_id)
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
    allowed: dict[uuid.UUID, bool] = {}
    for action, listed in (await access.chosen_groups(session, actor.workspace_id)).items():
        may = await permissions.is_allowed(session, actor, action)
        for group_id in listed:
            allowed[group_id] = allowed.get(group_id, True) and may
    return {
        group.id
        for group in groups
        if group.people_duty_adds
        or (
            group.clearance_rank is None
            and (
                group.role is None
                or (
                    actor.role.at_least(group.role)
                    and not _exceeds(own, dict.fromkeys(everywhere, group.role))
                )
            )
            and allowed.get(group.id, True)
            and not any(private[project_id] for project_id in opens[group.id])
            and not _exceeds(own, opens[group.id])
        )
    }


def needs_an_owner() -> ApiError:
    return refused(
        "duty.group_needs_owner",
        "This group opens more than you may give: an owner can let you add people to it",
    )


def needs_an_admin() -> ApiError:
    return refused("duty.needs_admin", "Only an owner or an admin can do this")
