"""A second calculation of what people reach, to compare with the first.

``syna.workspaces.access`` works out what counts and writes it. This module works it out
again from what was given, one person and one project at a time, sharing no code with it. The
tests compare the two after each test, and a job does every night: what differs is set to the
narrower of the two, and the owners read it in the audit log.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.db import SessionLocal
from syna.workspaces import access
from syna.workspaces.models import (
    Group,
    GroupMember,
    GroupProject,
    Project,
    ProjectMember,
    ProjectVisibility,
    Role,
    WorkspaceMember,
)

_LOW_TO_HIGH = [None, Role.GUEST, Role.VIEWER, Role.EDITOR, Role.ADMIN, Role.OWNER]


@dataclass(frozen=True)
class Difference:
    """A membership that is not what it should be: ``row`` is None when it is missing,
    ``expected`` when it should not be there."""

    user_id: uuid.UUID
    project_id: uuid.UUID | None
    row: Any
    expected: dict[str, Any] | None


class _Given:
    """All that was given in a workspace, and what comes of it at a time."""

    def __init__(self) -> None:
        self.now: datetime
        self.members: dict[uuid.UUID, Any] = {}
        self.projects: dict[uuid.UUID, Any] = {}
        self.rows: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
        self.groups: dict[uuid.UUID, Any] = {}
        self.groups_of: dict[uuid.UUID, list] = defaultdict(list)
        self.opened: dict[uuid.UUID, dict[uuid.UUID, Role]] = defaultdict(dict)

    def current_groups(self, user_id: uuid.UUID, at: datetime) -> list[uuid.UUID]:
        if self.members[user_id].given_role in (Role.OWNER, Role.GUEST):
            return []
        return [
            entry.group_id
            for entry in self.groups_of[user_id]
            if entry.ends_at is None or entry.ends_at > at
        ]

    def in_workspace(self, user_id: uuid.UUID, at: datetime) -> tuple[Role, int]:
        member = self.members[user_id]
        role, clearance = member.given_role, member.given_clearance_rank
        for group_id in self.current_groups(user_id, at):
            group = self.groups[group_id]
            if _higher(group.role, role):
                role = group.role
            if group.clearance_rank is not None and group.clearance_rank > clearance:
                clearance = group.clearance_rank
        return role, clearance

    def in_project(
        self, user_id: uuid.UUID, project_id: uuid.UUID, at: datetime
    ) -> tuple[bool, Role | None]:
        """Whether the person has a membership of the project, and the role it says."""
        member, row = self.members[user_id], self.rows.get((user_id, project_id))
        role, _ = self.in_workspace(user_id, at)
        by_hand = row is not None and row.by_hand and (row.ends_at is None or row.ends_at > at)
        without_groups = None
        if by_hand:
            without_groups = row.given_role or role
        elif (
            self.projects[project_id].visibility is ProjectVisibility.WORKSPACE
            and member.all_projects
        ):
            without_groups = role
        best = without_groups
        for group_id in self.current_groups(user_id, at):
            offered = self.opened[group_id].get(project_id)
            if _higher(offered, best):
                best = offered
        if best is not without_groups:
            return True, best
        return (True, row.given_role) if by_hand else (False, None)

    def holds_until(
        self, user_id: uuid.UUID, own_end: datetime | None, value: Callable[[datetime], Any]
    ) -> tuple[datetime | None, set[datetime | None]]:
        """The first end at which ``value`` is another, and the ends there are."""
        ends = {own_end, *(entry.ends_at for entry in self.groups_of[user_id])} - {None}
        coming = sorted(end for end in ends if end > self.now)
        current = value(self.now)
        return next((end for end in coming if value(end) != current), None), ends


def _higher(role: Role | None, than: Role | None) -> bool:
    return _LOW_TO_HIGH.index(role) > _LOW_TO_HIGH.index(than)


async def _read(session: AsyncSession, workspace_id: uuid.UUID) -> _Given:
    given = _Given()

    async def rows(model: Any) -> list[Any]:
        found = select(*model.__table__.c).where(model.workspace_id == workspace_id)
        return list((await session.execute(found)).all())

    given.now = await session.scalar(select(func.statement_timestamp()))
    given.members = {row.user_id: row for row in await rows(WorkspaceMember)}
    given.projects = {row.id: row for row in await rows(Project)}
    given.rows = {(row.user_id, row.project_id): row for row in await rows(ProjectMember)}
    given.groups = {row.id: row for row in await rows(Group)}
    for row in await rows(GroupMember):
        given.groups_of[row.user_id].append(row)
    for row in await rows(GroupProject):
        given.opened[row.group_id][row.project_id] = row.role
    return given


async def differences(session: AsyncSession, workspace_id: uuid.UUID) -> list[Difference]:
    """The memberships of the workspace that are not what was given comes to. Those whose end
    has come give nothing, and wait to be worked out again."""
    given = await _read(session, workspace_id)
    found = []

    def compare(user_id, project_id, row, expected, ends) -> None:
        if row is not None and row.valid_until is not None and row.valid_until <= given.now:
            return
        if row is None or expected is None:
            if row is not expected:
                found.append(Difference(user_id, project_id, row, expected))
            return
        until = expected["valid_until"]
        # An end earlier than needed only has it worked out again sooner.
        sooner = row.valid_until in ends and (until is None or row.valid_until <= until)
        if (row.valid_until != until and not sooner) or any(
            getattr(row, name) != value for name, value in expected.items() if name != "valid_until"
        ):
            found.append(Difference(user_id, project_id, row, expected))

    for user_id, member in given.members.items():
        role, clearance = given.in_workspace(user_id, given.now)
        until, ends = given.holds_until(
            user_id,
            member.ends_at,
            lambda at, user_id=user_id, end=member.ends_at: (
                end is not None and end <= at,
                given.in_workspace(user_id, at),
            ),
        )
        expected = {"role": role, "clearance_rank": clearance, "valid_until": until}
        compare(user_id, None, member, expected, ends)
    places = set(given.rows) | {
        (user_id, project_id)
        for user_id, entries in given.groups_of.items()
        for entry in entries
        for project_id in given.opened[entry.group_id]
    }
    for user_id, project_id in places:
        row = given.rows.get((user_id, project_id))
        there, role = given.in_project(user_id, project_id, given.now)
        until, ends = given.holds_until(
            user_id,
            row.ends_at if row is not None else None,
            lambda at, user_id=user_id, project_id=project_id: given.in_project(
                user_id, project_id, at
            ),
        )
        expected = {"role": role, "valid_until": until} if there else None
        compare(user_id, project_id, row, expected, ends)
    return found


async def check(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    """Compare the workspace, keep the narrower access where the two calculations differ and
    tell its owners. Returns how many people were found."""
    # Whatever changes an access holds its membership until it is worked out.
    await session.execute(
        select(WorkspaceMember.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.id)
        .with_for_update(key_share=True)
    )
    # Read as of one moment: people join, and projects are made, meanwhile.
    async with SessionLocal() as snapshot:
        await snapshot.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        found = await differences(snapshot, workspace_id)
        if not found:
            return 0
        own_roles = select(WorkspaceMember.user_id, WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id
        )
        roles = dict((await snapshot.execute(own_roles)).all())
    narrower: dict[Any, dict[str, Any] | None] = {}
    for difference in found:
        row, expected = difference.row, difference.expected
        if row is None:
            continue  # Less than was given: it stays so until somebody looks.
        if expected is None:
            narrower[row] = None
            continue
        kept = dict(expected)
        own = roles[difference.user_id] if difference.project_id is not None else None
        if _higher(expected["role"] or own, row.role or own):
            kept["role"] = row.role
        if "clearance_rank" in expected:
            kept["clearance_rank"] = min(row.clearance_rank, expected["clearance_rank"])
        ends = [end for end in (row.valid_until, expected["valid_until"]) if end is not None]
        kept["valid_until"] = min(ends, default=None)
        narrower[row] = kept
    people = {difference.user_id for difference in found}
    changed = await access.keep(session, narrower)
    await events.emit(
        session,
        "member.correct_access",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={"people": len(people), "user_ids": sorted(people), "narrowed": len(changed)},
    )
    if changed:
        await access.announce_many(session, workspace_id, changed, reason="check", audit=False)
    return len(people)
