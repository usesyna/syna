"""A group with no place left: who accepts an invitation comes in without it, and who takes
care of the group is told."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, func, null, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, weblinks
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal
from syna.workspaces import access
from syna.workspaces.models import Group, GroupMember, Invite, Role, Workspace, WorkspaceMember

KIND = "group_full"
GROUP = "group"


class _GroupSource:
    """A group, for the admins of its workspace and who is responsible for it."""

    name = GROUP

    def tenancy(self) -> Select:
        return select(Group.id, Group.workspace_id, null().label("project_id"))

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reached = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        managed = select(reached.c.workspace_id).where(reached.c.role.in_((Role.OWNER, Role.ADMIN)))
        return select(Group.id).where(
            Group.workspace_id.in_(select(reached.c.workspace_id)),
            or_(
                Group.workspace_id.in_(managed),
                Group.id.in_(
                    select(GroupMember.group_id).where(
                        GroupMember.user_id == principal.user_id,
                        GroupMember.is_responsible,
                        access.not_ended(GroupMember.ends_at),
                    )
                ),
            ),
        )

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
            readable = self.readable(principal, workspace_id).where(Group.id == source_id)
            if await session.scalar(readable) is not None:
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        ids = {item.source_id for item in notifications}
        rows = await session.execute(
            select(Group.id, func.coalesce(Group.title, Group.name), Workspace.slug)
            .join(Workspace, Workspace.id == Group.workspace_id)
            .where(Group.id.in_(ids), Group.id.in_(self.readable(principal, None)))
        )
        shown = {
            group_id: registry.Rendered(
                place=name, excerpt=None, path=f"{weblinks.people(slug)}?open=group:{group_id}"
            )
            for group_id, name, slug in rows
        }
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


registry.register_source(_GroupSource())


async def tell_full(
    session: AsyncSession, invite: Invite, user_id: uuid.UUID, group_ids: Collection[uuid.UUID]
) -> None:
    """``user_id`` accepted the invitation and is in none of these groups."""
    if not group_ids:
        return
    admins = await session.scalars(
        permissions.workspace_members_with_access(invite.workspace_id)
        .with_only_columns(WorkspaceMember.user_id)
        .where(WorkspaceMember.role.in_((Role.OWNER, Role.ADMIN)))
    )
    everywhere = set(admins)
    created = []
    for group_id in group_ids:
        responsible = await session.scalars(
            select(GroupMember.user_id).where(
                GroupMember.group_id == group_id,
                GroupMember.is_responsible,
                access.not_ended(GroupMember.ends_at),
            )
        )
        created += await registry.create(
            session,
            registry.Notice(
                kind=KIND,
                workspace_id=invite.workspace_id,
                user_ids=everywhere | set(responsible),
                source=registry.Ref(GROUP, group_id),
                target=registry.Ref("invite", invite.id),
                actor_id=user_id,
            ),
        )
    await registry.publish(session, created)
