"""The access of people to a workspace and its projects: worked out here, and only here.

What was given to a person by hand and what their groups give are kept apart
(``WorkspaceMember.given_role`` and the like, ``Group``). From both, this module writes what
counts in ``role``, ``clearance_rank`` and ``valid_until`` of ``workspace_members`` and
``project_members``, which is all that reading access looks at (``syna.permissions``).
Nothing else writes these tables. The rules:

* A group adds and never takes away: the higher role and the higher clearance count, among the
  person's own and those of their groups. Owners and guests get nothing from groups.
* In a project, the role given by hand counts until a group gives more there. A group opens
  its projects to its people also when they are private, or when the person is limited to some.
* What has an end counts until then. When the end of something that counted comes, the
  membership it was in gives nothing until it is worked out again (``valid_until``), which a
  job does within a minute: a job that stands still closes, and never leaves open. For who is
  limited to some projects, the end of one closes the workspace until then.

A change locks the memberships it touches first, in the order of their ids, as
``permissions.lock_readers`` does; a change of a group, or of a project that groups open,
the groups before them. Whoever joins holds the lock of the workspace instead.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, insert, or_, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from syna import events
from syna.db import matches_ids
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

# --- What is given by hand ----------------------------------------------------


async def join(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: Role,
    clearance_rank: int,
    all_projects: bool = True,
) -> None:
    """Make someone a member. The caller holds the lock of the workspace."""
    session.add(
        WorkspaceMember(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            clearance_rank=clearance_rank,
            all_projects=all_projects,
        )
    )
    await session.flush()


async def give(
    session: AsyncSession,
    member: WorkspaceMember,
    *,
    role: Role | None = None,
    clearance_rank: int | None = None,
    status: MembershipStatus | None = None,
    all_projects: bool | None = None,
) -> None:
    """Change what a person was given in the workspace. The caller locked the membership."""
    if role is not None:
        member.given_role = role
    if clearance_rank is not None:
        member.given_clearance_rank = clearance_rank
    if status is not None:
        member.status = status
    if all_projects is not None:
        member.all_projects = all_projects
    await session.flush()
    await _work_out(session, member.workspace_id, [member.user_id])


async def leave(session: AsyncSession, member: WorkspaceMember) -> None:
    """Remove a member, with their projects and their place in the groups."""
    await session.delete(member)
    await session.flush()


async def add_to_projects(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: Mapping[uuid.UUID, Role | None],
) -> None:
    """Add a person to projects by hand, each with a role in it (None: that of the workspace).
    Of a project they were added to already, change the role and leave the end."""
    there = set(
        await session.scalars(
            update(ProjectMember)
            .where(
                ProjectMember.workspace_id == workspace_id,
                ProjectMember.user_id == user_id,
                matches_ids(ProjectMember.project_id, roles.keys()),
            )
            .values(by_hand=True)
            .returning(ProjectMember.project_id)
            .execution_options(synchronize_session=False)
        )
    )
    for project_id, role in roles.items():
        if project_id in there:
            await session.execute(
                update(ProjectMember)
                .where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
                .values(given_role=role)
                .execution_options(synchronize_session=False)
            )
    if new := [project_id for project_id in roles if project_id not in there]:
        await session.execute(
            insert(ProjectMember),
            [
                {
                    "workspace_id": workspace_id,
                    "project_id": project_id,
                    "user_id": user_id,
                    "role": roles[project_id],
                    "given_role": roles[project_id],
                }
                for project_id in new
            ],
        )
    await _work_out(session, workspace_id, [user_id])


async def take_from_projects(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    project_ids: Collection[uuid.UUID] | None = None,
) -> None:
    """Undo that a person was added by hand to these projects, or to all."""
    stmt = update(ProjectMember).where(
        ProjectMember.workspace_id == workspace_id, ProjectMember.user_id == user_id
    )
    if project_ids is not None:
        stmt = stmt.where(matches_ids(ProjectMember.project_id, project_ids))
    await session.execute(
        stmt.values(by_hand=False, given_role=None, ends_at=None).execution_options(
            synchronize_session=False
        )
    )
    await _work_out(session, workspace_id, [user_id])


# --- Groups -------------------------------------------------------------------


async def _hold_groups(session: AsyncSession, which: ColumnElement[bool]) -> None:
    """What a group gives depends on its people and on whether its projects are open: a change
    of either locks the group first, and sees the one before it."""
    await session.execute(
        select(Group.id).where(which).order_by(Group.id).with_for_update(key_share=True)
    )


async def set_group_people(
    session: AsyncSession, group: Group, user_ids: Collection[uuid.UUID]
) -> None:
    """Make these the people of the group, in this order. Who stays keeps their end and their
    charge in it."""
    await _hold_groups(session, Group.id == group.id)
    before = set(
        await session.scalars(select(GroupMember.user_id).where(GroupMember.group_id == group.id))
    )
    if gone := before - set(user_ids):
        await session.execute(
            delete(GroupMember).where(
                GroupMember.group_id == group.id, matches_ids(GroupMember.user_id, gone)
            )
        )
    if user_ids:
        placed = postgresql.insert(GroupMember).values(
            [
                {
                    "workspace_id": group.workspace_id,
                    "group_id": group.id,
                    "user_id": user_id,
                    "position": position,
                    "added_by_id": events.request_context().user_id,
                }
                for position, user_id in enumerate(user_ids)
            ]
        )
        await session.execute(
            placed.on_conflict_do_update(
                index_elements=[GroupMember.group_id, GroupMember.user_id],
                set_={"position": placed.excluded.position},
            )
        )
    if await _gives(session, group):
        await settle(session, group.workspace_id, before ^ set(user_ids), reason="group")


async def remove_group(session: AsyncSession, group: Group) -> None:
    """Delete a group: its people keep what they have by other ways."""
    await _hold_groups(session, Group.id == group.id)
    people = await session.scalars(
        select(GroupMember.user_id).where(GroupMember.group_id == group.id)
    )
    gave = await _gives(session, group)
    await session.delete(group)
    await session.flush()
    if gave:
        await settle(session, group.workspace_id, people.all(), reason="group")


async def hold_group_people(session: AsyncSession, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Who is in a group that opens the project, their memberships locked: before the project
    is, as any change of access does. The groups are locked too, and get nobody meanwhile."""
    opening = select(GroupProject.group_id).where(GroupProject.project_id == project_id)
    await _hold_groups(session, Group.id.in_(opening))
    stmt = (
        select(WorkspaceMember.user_id)
        .join(
            GroupMember,
            and_(
                GroupMember.workspace_id == WorkspaceMember.workspace_id,
                GroupMember.user_id == WorkspaceMember.user_id,
            ),
        )
        .join(GroupProject, GroupProject.group_id == GroupMember.group_id)
        .where(GroupProject.project_id == project_id)
        .order_by(WorkspaceMember.id)
        .with_for_update(of=WorkspaceMember, key_share=True)
    )
    return list(await session.scalars(stmt))


async def _gives(session: AsyncSession, group: Group) -> bool:
    """Whether the group opens anything, or is only mentioned."""
    if group.role is not None or group.clearance_rank is not None:
        return True
    opened = select(GroupProject.id).where(GroupProject.group_id == group.id).limit(1)
    return await session.scalar(opened) is not None


# --- What counts --------------------------------------------------------------


async def settle(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    *,
    reason: str,
) -> set[uuid.UUID]:
    """Work out again what these people reach, after a change that is not of one person by
    hand: of a group, of an end that came. Said once, however many they are. Returns those
    whose access changed."""
    changed = await _work_out(session, workspace_id, user_ids)
    if changed:
        await announce_many(session, workspace_id, changed, reason=reason)
    return changed


async def end_expired(session: AsyncSession) -> None:
    """Work out again the memberships in which something came to its end."""
    due: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for model in (WorkspaceMember, ProjectMember):
        for workspace_id, user_id in await session.execute(
            select(model.workspace_id, model.user_id).where(model.valid_until <= func.now())
        ):
            due[workspace_id].add(user_id)
    for workspace_id in sorted(due):
        await settle(session, workspace_id, due[workspace_id], reason="end")


type _Offers[T] = list[tuple[T, datetime | None]]


@dataclass(slots=True)
class _FromGroups:
    """What the groups of some people give each of them, with its end."""

    roles: dict[uuid.UUID, _Offers[Role]]
    clearances: dict[uuid.UUID, _Offers[int]]
    projects: dict[uuid.UUID, dict[uuid.UUID, _Offers[Role]]]
    # Of these projects, those open to the workspace.
    open_projects: set[uuid.UUID]


async def _from_groups(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID], now: datetime
) -> _FromGroups:
    found = _FromGroups(
        defaultdict(list), defaultdict(list), defaultdict(lambda: defaultdict(list)), set()
    )
    current = and_(
        GroupMember.workspace_id == workspace_id,
        matches_ids(GroupMember.user_id, user_ids),
        or_(GroupMember.ends_at.is_(None), GroupMember.ends_at > now),
    )
    for user_id, end, role, rank in await session.execute(
        select(GroupMember.user_id, GroupMember.ends_at, Group.role, Group.clearance_rank)
        .join(Group, Group.id == GroupMember.group_id)
        .where(current, or_(Group.role.is_not(None), Group.clearance_rank.is_not(None)))
    ):
        if role is not None:
            found.roles[user_id].append((role, end))
        if rank is not None:
            found.clearances[user_id].append((rank, end))
    for user_id, end, project_id, role, visibility in await session.execute(
        select(
            GroupMember.user_id,
            GroupMember.ends_at,
            GroupProject.project_id,
            GroupProject.role,
            Project.visibility,
        )
        .join(GroupProject, GroupProject.group_id == GroupMember.group_id)
        .join(Project, Project.id == GroupProject.project_id)
        .where(current)
    ):
        found.projects[user_id][project_id].append((role, end))
        if visibility is ProjectVisibility.WORKSPACE:
            found.open_projects.add(project_id)
    return found


def _best[T](
    given: T, offers: _Offers[T], order: Callable[[T], int]
) -> tuple[T, datetime | None, bool]:
    """The highest of what is there already and what groups offer, until when a group gives
    it, and whether one does."""
    top = max((order(value) for value, _ in offers), default=None)
    if top is None or (given is not None and top <= order(given)):
        return given, None, False
    ends = [end for value, end in offers if order(value) == top]
    value = next(value for value, _ in offers if order(value) == top)
    return value, None if None in ends else max(ends), True


def _first(*ends: datetime | None) -> datetime | None:
    return min((end for end in ends if end is not None), default=None)


def _role_order(role: Role) -> int:
    return role.order


async def _work_out(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Write what counts for these people, where it is not what is there. Returns them."""
    if not user_ids:
        return set()
    now = await session.scalar(select(func.statement_timestamp()))
    assert now is not None
    members = (
        await session.execute(
            select(*WorkspaceMember.__table__.c)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                matches_ids(WorkspaceMember.user_id, user_ids),
            )
            .order_by(WorkspaceMember.id)
            .with_for_update(key_share=True)
        )
    ).all()
    groups = await _from_groups(session, workspace_id, user_ids, now)
    results: dict[Any, dict[str, Any]] = {}
    for row in members:
        role, clearance = (row.given_role, None), (row.given_clearance_rank, None)
        if row.given_role in (Role.OWNER, Role.GUEST):
            groups.projects.pop(row.user_id, None)
        else:
            role = _best(row.given_role, groups.roles[row.user_id], _role_order)
            clearance = _best(row.given_clearance_rank, groups.clearances[row.user_id], int)
        results[row] = {
            "role": role[0],
            "clearance_rank": clearance[0],
            "valid_until": _first(row.ends_at, role[1], clearance[1]),
        }
        if row.ends_at is not None and row.ends_at <= now:
            # Their place in the workspace came to its end: they stay, without access.
            results[row] |= {
                "status": MembershipStatus.SUSPENDED,
                "ends_at": None,
                "valid_until": _first(role[1], clearance[1]),
            }
    changed = await _write(session, WorkspaceMember, results)
    roles = {row.user_id: result["role"] for row, result in results.items()}
    everywhere = {row.user_id for row in members if row.all_projects}
    return changed | await _work_out_projects(session, workspace_id, roles, everywhere, groups, now)


async def _work_out_projects(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    roles: dict[uuid.UUID, Role],
    everywhere: set[uuid.UUID],
    groups: _FromGroups,
    now: datetime,
) -> set[uuid.UUID]:
    """``roles``: what counts in the workspace for each person; ``everywhere``: who reaches
    every open project."""
    # Only where a group or an end has a say: elsewhere what was given by hand is what counts.
    offered = {project_id for projects in groups.projects.values() for project_id in projects}
    there = await session.execute(
        select(*ProjectMember.__table__.c)
        .where(
            ProjectMember.workspace_id == workspace_id,
            matches_ids(ProjectMember.user_id, roles.keys()),
            or_(
                ProjectMember.role.is_distinct_from(ProjectMember.given_role),
                ProjectMember.valid_until.is_distinct_from(ProjectMember.ends_at),
                ProjectMember.ends_at <= now,
                ~ProjectMember.by_hand,
                matches_ids(ProjectMember.project_id, offered),
            ),
        )
        .order_by(ProjectMember.id)
        .with_for_update()
    )
    rows = {(row.user_id, row.project_id): row for row in there}
    places = rows.keys() | {
        (user_id, project_id)
        for user_id, projects in groups.projects.items()
        for project_id in projects
    }
    results: dict[Any, dict[str, Any]] = {}
    gone, new = [], []
    for user_id, project_id in places:
        row = rows.get((user_id, project_id))
        by_hand = row is not None and row.by_hand and (row.ends_at is None or row.ends_at > now)
        base = None
        if by_hand:
            base = row.given_role or roles[user_id]
        elif project_id in groups.open_projects and user_id in everywhere:
            base = roles[user_id]
        offers = groups.projects[user_id][project_id] if user_id in groups.projects else []
        role, until, by_group = _best(base, offers, _role_order)
        if by_group:
            result = {"role": role, "valid_until": until}
        elif by_hand:
            result = {"role": row.given_role, "valid_until": row.ends_at}
        else:
            result = None
        if row is not None and result is not None:
            results[row] = result
        elif row is not None:
            gone.append(row)
        elif result is not None:
            new.append(
                {
                    "workspace_id": workspace_id,
                    "project_id": project_id,
                    "user_id": user_id,
                    "by_hand": False,
                    "given_role": None,
                    **result,
                }
            )
    changed = await _write(session, ProjectMember, results)
    await _drop(session, gone)
    if new:
        await session.execute(insert(ProjectMember), new)
    return changed | {row.user_id for row in gone} | {row["user_id"] for row in new}


async def keep(
    session: AsyncSession, results: Mapping[Any, dict[str, Any] | None]
) -> set[uuid.UUID]:
    """Write what the nightly check decided for these rows of either table, None to remove
    one. Returns the people."""
    of_projects = {row: result for row, result in results.items() if hasattr(row, "project_id")}
    gone = [row for row, result in of_projects.items() if result is None]
    await _drop(session, gone)
    changed = {row.user_id for row in gone}
    for model, rows in (
        (WorkspaceMember, results.keys() - of_projects.keys()),
        (ProjectMember, of_projects.keys() - set(gone)),
    ):
        changed |= await _write(session, model, {row: results[row] or {} for row in rows})
    return changed


async def _drop(session: AsyncSession, rows: list[Any]) -> None:
    if not rows:
        return
    await session.execute(
        delete(ProjectMember)
        .where(matches_ids(ProjectMember.id, [row.id for row in rows]))
        .execution_options(synchronize_session=False)
    )
    for row in rows:
        if held := _held(session, ProjectMember, row.id):
            session.expunge(held)


def _held(session: AsyncSession, model: type, row_id: uuid.UUID) -> Any:
    return session.sync_session.identity_map.get(session.sync_session.identity_key(model, row_id))


async def _write(
    session: AsyncSession, model: type, results: Mapping[Any, dict[str, Any]]
) -> set[uuid.UUID]:
    """Write the results that differ from their row, also in what the session holds."""
    different = {
        row: result
        for row, result in results.items()
        if any(getattr(row, name) != value for name, value in result.items())
    }
    if different:
        await session.execute(
            update(model), [{"id": row.id, **result} for row, result in different.items()]
        )
        for row, result in different.items():
            if held := _held(session, model, row.id):
                for name, value in result.items():
                    set_committed_value(held, name, value)
    return {row.user_id for row in different}


# --- Telling ------------------------------------------------------------------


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


async def announce_many(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
    *,
    reason: str,
    audit: bool = True,
) -> None:
    """One event for what a change did to the access of many: everything that follows the
    access of a person follows this one too (``tests/test_access.py``)."""
    await session.flush()
    await events.emit(
        session,
        "member.change_access",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={"reason": reason, "people": len(user_ids), "user_ids": sorted(user_ids)},
        payload={"access_user_ids": sorted(user_ids)},
        audit=audit,
    )
    await announce(session, workspace_id, user_ids)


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
