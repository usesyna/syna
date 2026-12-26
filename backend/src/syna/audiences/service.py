"""Creating audiences and deciding who is in them.

For the domain that owns the restricted content (messaging): these functions
check nothing about the caller. They add and flush; the caller commits.

Guests of a workspace are never in an audience: an audience decides who reads
content in the memory, which guests never read. Adding one is skipped.
"""

import uuid
from collections.abc import Iterable

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.audiences.models import Audience, AudienceMember
from syna.workspaces.models import Role, WorkspaceMember

__all__ = [
    "add_audience_members",
    "create_audience",
    "delete_audience",
    "list_audience_members",
    "remove_audience_members",
    "set_audience_members",
]


async def _get(session: AsyncSession, audience_id: uuid.UUID) -> Audience:
    audience = await session.get(Audience, audience_id, with_for_update=True)
    if audience is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audience not found")
    return audience


def _audited(audience: Audience) -> bool:
    """Who is in a direct conversation is not for the audit log, which the owners and
    admins of the workspace read: its events reach the subscribers only."""
    return not audience.direct and audience.page_owner_id is None and audience.row_id is None


async def list_audience_members(session: AsyncSession, audience_id: uuid.UUID) -> set[uuid.UUID]:
    members = await session.scalars(
        select(AudienceMember.user_id).where(AudienceMember.audience_id == audience_id)
    )
    return set(members)


async def _change_members(
    session: AsyncSession, audience: Audience, *, add: set[uuid.UUID], remove: set[uuid.UUID]
) -> None:
    if add:
        roles = dict(
            (
                await session.execute(
                    select(WorkspaceMember.user_id, WorkspaceMember.role).where(
                        WorkspaceMember.workspace_id == audience.workspace_id,
                        WorkspaceMember.user_id.in_(add),
                    )
                )
            ).all()
        )
        if set(roles) != add:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Only members of the workspace can be in an audience",
            )
        add = {user_id for user_id, role in roles.items() if role is not Role.GUEST}
        session.add_all(
            AudienceMember(
                workspace_id=audience.workspace_id, audience_id=audience.id, user_id=user
            )
            for user in add
        )
    if remove:
        await session.execute(
            delete(AudienceMember).where(
                AudienceMember.audience_id == audience.id, AudienceMember.user_id.in_(remove)
            )
        )
    await session.flush()
    if add or remove:
        await events.emit(
            session,
            "audience.change_members",
            workspace_id=audience.workspace_id,
            target_type="audience",
            target_id=audience.id,
            metadata={"added": sorted(add), "removed": sorted(remove)},
            audit=_audited(audience),
        )


async def create_audience(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID] = (),
    *,
    direct: bool = False,
    page_owner_id: uuid.UUID | None = None,
    row_id: uuid.UUID | None = None,
) -> Audience:
    """Create an audience of the workspace with these members. Without members, nobody reads.

    ``direct`` marks the audience of a direct conversation: a token limited to
    some projects or capped at a level never reaches its content.
    """
    audience = Audience(
        workspace_id=workspace_id, direct=direct, page_owner_id=page_owner_id, row_id=row_id
    )
    session.add(audience)
    await session.flush()
    await events.emit(
        session,
        "audience.create",
        workspace_id=workspace_id,
        target_type="audience",
        target_id=audience.id,
        audit=_audited(audience),
    )
    await _change_members(session, audience, add=set(user_ids), remove=set())
    return audience


async def set_audience_members(
    session: AsyncSession, audience_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    """Make these users the members of the audience, removing everybody else."""
    audience = await _get(session, audience_id)
    wanted, current = set(user_ids), await list_audience_members(session, audience_id)
    await _change_members(session, audience, add=wanted - current, remove=current - wanted)


async def add_audience_members(
    session: AsyncSession, audience_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    audience = await _get(session, audience_id)
    current = await list_audience_members(session, audience_id)
    await _change_members(session, audience, add=set(user_ids) - current, remove=set())


async def remove_audience_members(
    session: AsyncSession, audience_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    audience = await _get(session, audience_id)
    current = await list_audience_members(session, audience_id)
    await _change_members(session, audience, add=set(), remove=set(user_ids) & current)


async def delete_audience(session: AsyncSession, audience_id: uuid.UUID) -> None:
    """Delete an audience nothing refers to any more.

    Content that still carries it must be removed first: it would otherwise
    become readable by everyone who reaches its project.
    """
    audience = await _get(session, audience_id)
    workspace_id, audited = audience.workspace_id, _audited(audience)
    try:
        async with session.begin_nested():
            await session.delete(audience)
            await session.flush()
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The audience still restricts content: remove that content first",
        ) from None
    await events.emit(
        session,
        "audience.delete",
        workspace_id=workspace_id,
        target_type="audience",
        target_id=audience_id,
        audit=audited,
    )
