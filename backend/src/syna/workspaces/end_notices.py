"""An access that is about to end is told a week before, or at once when it was given for less:
to the person, and to who looks after what they have it from."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, Select, and_, func, literal, null, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, weblinks
from syna.auth.models import User
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal
from syna.workspaces import access, ends
from syna.workspaces.models import (
    Group,
    GroupMember,
    Project,
    ProjectMember,
    Role,
    Workspace,
    WorkspaceMember,
)

KIND = "access_end"
NOTICE = timedelta(days=7)


def _responsible_groups(principal: Principal) -> Select:
    return select(GroupMember.group_id).where(
        GroupMember.user_id == principal.user_id,
        GroupMember.is_responsible,
        access.not_ended(GroupMember.ends_at),
    )


def _coming(model: type[access.WithEnd]) -> ColumnElement[bool]:
    return and_(model.ends_at.is_not(None), model.ends_at > func.now())


class _EndSource:
    """A place somebody has until a day: in the workspace, in a project or in a group."""

    name = KIND

    def tenancy(self) -> Select:
        found = union_all(
            select(WorkspaceMember.id, WorkspaceMember.workspace_id, null().label("project_id")),
            select(ProjectMember.id, ProjectMember.workspace_id, ProjectMember.project_id),
            select(GroupMember.id, GroupMember.workspace_id, null()),
        ).subquery()
        return select(found.c.id, found.c.workspace_id, found.c.project_id)

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reached = permissions.workspace_scope(
            principal, workspace_id=workspace_id, guests=True
        ).subquery()
        spaces = select(reached.c.workspace_id)
        managed = spaces.where(reached.c.role.in_((Role.OWNER, Role.ADMIN)))
        projects = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
        kept = select(projects.c.project_id).where(projects.c.role.in_((Role.OWNER, Role.ADMIN)))
        me = principal.user_id
        found = union_all(
            *(
                select(model.id).where(
                    _coming(model),
                    model.workspace_id.in_(spaces),
                    or_(model.user_id == me, looked_after),
                )
                for model, looked_after in (
                    (WorkspaceMember, WorkspaceMember.workspace_id.in_(managed)),
                    (ProjectMember, ProjectMember.project_id.in_(kept)),
                    (
                        GroupMember,
                        or_(
                            GroupMember.workspace_id.in_(managed),
                            GroupMember.group_id.in_(_responsible_groups(principal)),
                        ),
                    ),
                )
            )
        ).subquery()
        return select(found.c.id)

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            ids = self.readable(principal, workspace_id).subquery()
            if await session.scalar(select(ids.c.id).where(ids.c.id == source_id)):
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        readable = self.readable(principal, None).subquery()
        ids = select(readable.c.id).where(
            readable.c.id.in_({item.source_id for item in notifications})
        )
        shown = {}
        for model, place, what in (
            (WorkspaceMember, Workspace.name, "workspace"),
            (ProjectMember, Project.name, "project"),
            (GroupMember, func.coalesce(Group.title, Group.name), "group"),
        ):
            stmt = (
                select(model, User.name, place, literal(what), Workspace)
                .join(User, User.id == model.user_id)
                .join(Workspace, Workspace.id == model.workspace_id)
                .where(model.id.in_(ids))
            )
            if model is ProjectMember:
                stmt = stmt.join(Project, Project.id == ProjectMember.project_id)
            elif model is GroupMember:
                stmt = stmt.join(Group, Group.id == GroupMember.group_id)
            for row, name, where, kind, workspace in await session.execute(stmt):
                mine = row.user_id == principal.user_id
                shown[row.id] = registry.Rendered(
                    place=where,
                    excerpt=None,
                    path=weblinks.workspace(workspace.slug)
                    if mine
                    else weblinks.people(workspace.slug),
                    extra={
                        "of": kind,
                        "person": None if mine else name,
                        "ends_on": ends.last_day(row.ends_at, ends.zone_of(workspace)),
                    },
                )
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


registry.register_source(_EndSource())


async def _looked_after_by(session: AsyncSession, row: access.WithEnd) -> set[uuid.UUID]:
    """Who takes care of what a person has: of a group, who is responsible for it; of a
    project, those given its administration; otherwise the admins of the workspace."""
    if isinstance(row, GroupMember):
        found = select(GroupMember.user_id).where(
            GroupMember.group_id == row.group_id,
            GroupMember.is_responsible,
            access.not_ended(GroupMember.ends_at),
        )
    elif isinstance(row, ProjectMember):
        found = select(ProjectMember.user_id).where(
            ProjectMember.project_id == row.project_id,
            ProjectMember.role == Role.ADMIN,
            access.not_ended(ProjectMember.valid_until),
        )
    else:
        found = None
    if found is not None:
        people = set(await session.scalars(found)) - {row.user_id}
        if people := await permissions.members_with_access(session, row.workspace_id, people):
            return people
    admins = permissions.workspace_members_with_access(row.workspace_id).where(
        WorkspaceMember.role.in_((Role.OWNER, Role.ADMIN)), WorkspaceMember.user_id != row.user_id
    )
    return set(await session.scalars(admins))


async def tell(session: AsyncSession) -> int:
    """Notify of the ends that are near; the caller commits."""
    rows = await access.ending(session, datetime.now(UTC) + NOTICE)
    created = []
    for row in rows:
        assert row.ends_at is not None
        # Who is suspended has nothing that ends.
        if not await permissions.members_with_access(
            session, row.workspace_id, [row.user_id], guests=True
        ):
            continue
        created += await registry.create(
            session,
            registry.Notice(
                kind=KIND,
                workspace_id=row.workspace_id,
                user_ids={row.user_id, *await _looked_after_by(session, row)},
                source=registry.Ref(KIND, row.id),
                # Another end is another notice.
                target=registry.Ref(KIND, uuid.uuid5(row.id, row.ends_at.isoformat())),
            ),
        )
    await access.told(session, rows)
    await registry.publish(session, created)
    return len(rows)
