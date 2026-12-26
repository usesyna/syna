"""Rows assigned to people who are invited but have not joined yet.

A person property names an invited person with the id of their invitation, next to the ids
of accounts. The invitation keeps its id when its link is replaced, when it expires and when
the same address is invited again before it is withdrawn, so the assignment holds until then.

It never gives access: whoever reads, is notified or is counted is always an account, and the
id of an invitation is none. The address is told only by :func:`people`, to who may see the
invitations of the workspace; everything written or computed (exports, formulas, the text
given to search and to models, sites) says :data:`INVITED`, whoever it is for, because it can
end up in front of others.

``syna.databases.handover`` puts the account in its place when the invitation is accepted.
"""

import uuid
from collections.abc import Collection, Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.db import matches_ids
from syna.workspaces.models import Invite, Role, WorkspaceMember
from syna.workspaces.schemas import InvitedPerson

# How an invited person reads wherever the address must not be given.
INVITED = "Invited person"


def sees_invites(access: permissions.WorkspaceAccess | None) -> bool:
    """Whether the caller may know who is invited: the rule of the list of invitations."""
    return access is not None and permissions.has_duty(access, permissions.Duty.PEOPLE)


async def invited_among(session: AsyncSession, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The ids that stand for a person who has not joined yet."""
    if not ids:
        return set()
    return set(
        await session.scalars(
            select(Invite.id).where(matches_ids(Invite.id, ids), Invite.accepted_at.is_(None))
        )
    )


async def labels(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, str]:
    """How the people still invited to a workspace read, by the id a property holds."""
    waiting = select(Invite.id).where(
        Invite.workspace_id == workspace_id, Invite.accepted_at.is_(None)
    )
    return {str(invite_id): INVITED for invite_id in await session.scalars(waiting)}


async def joined_among(
    session: AsyncSession, workspace_id: Any, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The accounts of the invitations to a workspace (its id, or a query of it) among ``ids``
    accepted since: what a client that read the rows before still sends, or a filter kept
    elsewhere still says."""
    if not ids:
        return {}
    found = await session.execute(
        select(Invite.id, Invite.accepted_by_id).where(
            matches_ids(Invite.id, ids),
            Invite.workspace_id == workspace_id,
            Invite.accepted_by_id.is_not(None),
        )
    )
    return dict(found.tuples().all())


async def settle(
    session: AsyncSession, workspace_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> tuple[set[uuid.UUID], dict[uuid.UUID, uuid.UUID]]:
    """Of the ids a write names that are no member: those of people still invited to the
    workspace, and the member each invitation accepted meanwhile became."""
    if not ids:
        return set(), {}
    waiting = set(
        await session.scalars(
            select(Invite.id).where(
                Invite.id.in_(ids),
                Invite.workspace_id == workspace_id,
                Invite.accepted_at.is_(None),
            )
        )
    )
    joined = await joined_among(session, workspace_id, set(ids) - waiting)
    members = set(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id.in_(joined.values()),
            )
        )
    )
    return waiting, {old: new for old, new in joined.items() if new in members}


async def people(
    session: AsyncSession,
    access: permissions.WorkspaceAccess,
    ids: Collection[uuid.UUID] | None = None,
) -> list[InvitedPerson]:
    """The people to choose from, for who sees the invitations; or, with ``ids``, what each of
    those stands for: the address and the state only for who sees the invitations."""
    sees = sees_invites(access)
    stmt = select(Invite, (Invite.expires_at > func.now()).label("valid")).where(
        Invite.workspace_id == access.workspace_id
    )
    if ids is not None:
        stmt = stmt.where(Invite.id.in_(ids))
    elif sees:
        # A guest only takes part in conversations.
        stmt = stmt.where(
            Invite.accepted_at.is_(None), Invite.expires_at > func.now(), Invite.role != Role.GUEST
        )
    else:
        return []
    found = []
    for invite, valid in await session.execute(stmt.order_by(Invite.email, Invite.id)):
        if invite.accepted_at is not None:
            if invite.accepted_by_id is not None:
                found.append(
                    InvitedPerson(id=invite.id, state="joined", user_id=invite.accepted_by_id)
                )
        elif sees:
            state = "pending" if valid else "expired"
            found.append(InvitedPerson(id=invite.id, state=state, email=invite.email))
        else:
            found.append(InvitedPerson(id=invite.id, state="invited"))
    return found


def swapped(value: Any, old: Collection[str], new: str | None) -> Any:
    """``value`` with ``new`` wherever it names one of ``old``, once in each list; without a
    ``new``, lists lose them and the rest stays."""
    if isinstance(value, str):
        return new if new is not None and value in old else value
    if isinstance(value, Mapping):
        return {swapped(key, old, new): swapped(item, old, new) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    if not any(isinstance(item, str) and item in old for item in value):
        return [swapped(item, old, new) for item in value]
    kept: list[Any] = []
    for item in value:
        if isinstance(item, str) and item in old:
            if new is None:
                continue
            item = new
        else:
            item = swapped(item, old, new)
        if item not in kept:
            kept.append(item)
    return kept


def renamed(value: Any, ids: Mapping[str, str]) -> Any:
    """``value`` with the account in the place of each invitation of ``ids``."""
    for old, new in ids.items():
        value = swapped(value, [old], new)
    return value
