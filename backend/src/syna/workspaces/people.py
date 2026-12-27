"""Which people of a workspace a caller may know of.

A member knows everybody. An external person (``WorkspaceMember.is_external``) knows the
people who reach one of their projects, those they share a conversation with, and no other:
wherever a name, an address or a list of people is given, it goes through this module. A run
of an agent knows no more than the person who asked for it. Bots and agents are not people,
and are named to everybody.

Guests are not decided here: they reach a short list of routes, which show them the people of
their conversations only (``syna.messaging.guests``).
"""

import uuid
from collections.abc import Collection, Iterable, Sequence

from sqlalchemy import ColumnElement, and_, case, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User, UserKind
from syna.db import matches_ids
from syna.permissions import Principal
from syna.workspaces.models import Role, WorkspaceMember

#: What an external person may know, by the workspace where they are external.
Limits = dict[uuid.UUID, set[uuid.UUID]]


def _external():
    return select(WorkspaceMember.workspace_id, WorkspaceMember.user_id).where(
        WorkspaceMember.is_external, WorkspaceMember.role != Role.GUEST
    )


async def _known_to(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> set[uuid.UUID]:
    from syna.messaging.access import readable_conversations
    from syna.messaging.models import Conversation, ConversationMember

    person = Principal(user_id=user_id, two_step_verified=True)
    theirs = permissions.access_scope(person, workspace_id=workspace_id).subquery()
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    beside = await session.scalars(
        select(overview.c.user_id)
        .where(overview.c.project_id.in_(select(theirs.c.project_id)))
        .distinct()
    )
    # Of a channel only the guests: its members who still read it reach the project, and who
    # was in it once stays in the list.
    talking = await session.scalars(
        select(ConversationMember.user_id)
        .join(Conversation, Conversation.id == ConversationMember.conversation_id)
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == ConversationMember.workspace_id,
                WorkspaceMember.user_id == ConversationMember.user_id,
            ),
        )
        .where(
            Conversation.id.in_(
                readable_conversations(person, workspace_id=workspace_id).with_only_columns(
                    Conversation.id
                )
            ),
            or_(Conversation.project_id.is_(None), WorkspaceMember.role == Role.GUEST),
        )
        .distinct()
    )
    return {user_id, *beside, *talking}


async def limits(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID | None = None
) -> Limits:
    """The workspaces where the caller is external, with the people they may know of there.
    Empty for everybody else."""
    askers = {principal.user_id, principal.asked_by_id or principal.user_id}
    stmt = _external().where(WorkspaceMember.user_id.in_(askers))
    if workspace_id is not None:
        stmt = stmt.where(WorkspaceMember.workspace_id == workspace_id)
    found: Limits = {}
    for where, user_id in (await session.execute(stmt)).all():
        known = await _known_to(session, where, user_id)
        found[where] = found[where] & known if where in found else known
    return found


async def outside(session: AsyncSession, principals: Sequence[Principal]) -> list[Principal]:
    """Those among the callers with a limit to who they may know of (:func:`limits`), found
    with one query however many they are."""
    asking = {
        user_id
        for person in principals
        for user_id in (person.user_id, person.asked_by_id)
        if user_id is not None
    }
    if not asking:
        return []
    external = _external().subquery()
    found = set(
        await session.scalars(
            select(external.c.user_id).where(matches_ids(external.c.user_id, asking))
        )
    )
    return [one for one in principals if found & {one.user_id, one.asked_by_id}]


async def seen(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> set[uuid.UUID] | None:
    """The people of the workspace the caller may know of; None: everybody."""
    return (await limits(session, principal, workspace_id)).get(workspace_id)


def among(column: ColumnElement[uuid.UUID], known: set[uuid.UUID] | None) -> ColumnElement[bool]:
    """The condition on a column of people for what :func:`seen` answered."""
    return true() if known is None else matches_ids(column, known)


def among_in(
    found: Limits, workspace: ColumnElement[uuid.UUID], person: ColumnElement[uuid.UUID]
) -> ColumnElement[bool]:
    """The condition on a person of a workspace, for what :func:`limits` answered."""
    return and_(
        true(), *(or_(workspace != where, matches_ids(person, k)) for where, k in found.items())
    )


def named(found: Limits, workspace: ColumnElement[uuid.UUID], user=User) -> ColumnElement:
    """The name of an account as a column, null for a person the caller may not know of."""
    allowed = or_(
        user.kind != UserKind.PERSON,
        user.deleted_at.is_not(None),
        among_in(found, workspace, user.id),
    )
    return case((allowed, user.name), else_=None)


async def unknown(
    session: AsyncSession, principal: Principal, user_ids: Iterable[uuid.UUID | None]
) -> set[uuid.UUID]:
    """Those among ``user_ids`` the caller may not know of from any of their workspaces."""
    ids = {user_id for user_id in user_ids if user_id is not None}
    found = await limits(session, principal) if ids else {}
    if not found:
        return set()
    scope = permissions.workspace_scope(principal).subquery()
    elsewhere = select(WorkspaceMember.user_id).where(
        WorkspaceMember.workspace_id.in_(select(scope.c.workspace_id)),
        WorkspaceMember.workspace_id.not_in(list(found)),
    )
    return set(
        await session.scalars(
            select(User.id).where(
                User.id.in_(ids - set().union(*found.values())),
                User.kind == UserKind.PERSON,
                # A deleted account names nobody.
                User.deleted_at.is_(None),
                User.id.not_in(elsewhere),
            )
        )
    )


async def names(
    session: AsyncSession, principal: Principal, user_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    """The names of these accounts, without the people the caller may not know of."""
    ids = {user_id for user_id in user_ids if user_id is not None}
    if not ids:
        return {}
    ids -= await unknown(session, principal, ids)
    rows = await session.execute(select(User.id, User.name).where(User.id.in_(ids)))
    return dict(rows.all())


def _author_id(item) -> uuid.UUID | None:
    """The person who wrote an item: of a message, the external id of its author."""
    if item.author_user_id is not None or item.author_external_id is None:
        return item.author_user_id
    try:
        return uuid.UUID(item.author_external_id)
    except ValueError:
        return None


async def authors(session: AsyncSession, principal: Principal, items: Iterable) -> list[str | None]:
    """The author of each of these items of the memory, in order, as the caller may read it."""
    items = list(items)
    hidden = await unknown(session, principal, map(_author_id, items))
    return [None if _author_id(item) in hidden else item.author_name for item in items]


async def who_know(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    person_id: uuid.UUID,
    user_ids: Collection[uuid.UUID],
) -> set[uuid.UUID]:
    """Those among ``user_ids``, members of the workspace, who may know of the person."""
    external = await session.execute(
        _external().where(
            WorkspaceMember.workspace_id == workspace_id,
            matches_ids(WorkspaceMember.user_id, user_ids),
        )
    )
    unaware = {
        user_id
        for _, user_id in external.all()
        if person_id not in await _known_to(session, workspace_id, user_id)
    }
    return set(user_ids) - unaware
