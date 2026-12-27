"""The lists of a review: who is written down, who answers for whom, what still counts."""

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Select, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.reviews.models import AccessReview, AccessReviewEntry, AccessReviewList, Answer, ListKind
from syna.workspaces import access, ends
from syna.workspaces.models import (
    Group,
    GroupMember,
    Project,
    ProjectMember,
    ProjectVisibility,
    Workspace,
    WorkspaceMember,
)

#: The stage in which the owners answer for everybody.
OWNERS = 3
RESPONSIBLE = "responsible"
_MANAGERS = (Role.OWNER, Role.ADMIN)
_HAS_DUTIES = func.cardinality(WorkspaceMember.duties) > 0


# --- What still counts --------------------------------------------------------


def _in_group(*more: ColumnElement[bool]) -> ColumnElement[bool]:
    return (
        select(GroupMember.id)
        .where(
            GroupMember.group_id == AccessReviewList.target_id,
            GroupMember.user_id == AccessReviewEntry.user_id,
            access.not_ended(GroupMember.ends_at),
            *more,
        )
        .correlate(AccessReviewList, AccessReviewEntry)
        .exists()
    )


def still_held() -> ColumnElement[bool]:
    """Whether the person of an entry still has what the list is about."""
    in_project = (
        select(ProjectMember.id)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.project_id == AccessReviewList.target_id,
            ProjectMember.user_id == AccessReviewEntry.user_id,
            access.added_by_hand(),
            Project.trashed_at.is_(None),
        )
        .correlate(AccessReviewList, AccessReviewEntry)
        .exists()
    )
    administers = (
        select(WorkspaceMember.id)
        .where(
            WorkspaceMember.workspace_id == AccessReviewList.target_id,
            WorkspaceMember.user_id == AccessReviewEntry.user_id,
            or_(WorkspaceMember.role.in_(_MANAGERS), _HAS_DUTIES),
        )
        .correlate(AccessReviewList, AccessReviewEntry)
        .exists()
    )
    kind = AccessReviewList.kind
    return or_(
        and_(kind == ListKind.GROUP, _in_group()),
        and_(kind == ListKind.PROJECT, in_project),
        and_(kind == ListKind.ADMINS, administers),
    )


def in_trash() -> ColumnElement[bool]:
    """Whether a list is of a project in the trash, that nobody opens until it is restored."""
    return and_(
        AccessReviewList.kind == ListKind.PROJECT,
        select(Project.id)
        .where(Project.id == AccessReviewList.target_id, Project.trashed_at.is_not(None))
        .correlate(AccessReviewList)
        .exists(),
    )


def by_group() -> ColumnElement[bool]:
    """Whether a person removed from a project, or no longer in it, opens it through a group."""
    return and_(
        AccessReviewList.kind == ListKind.PROJECT,
        AccessReviewEntry.answer.is_distinct_from(Answer.KEEP),
        select(ProjectMember.id)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.project_id == AccessReviewList.target_id,
            ProjectMember.user_id == AccessReviewEntry.user_id,
            Project.trashed_at.is_(None),
            ~access.added_by_hand(),
            access.not_ended(ProjectMember.valid_until),
        )
        .correlate(AccessReviewList, AccessReviewEntry)
        .exists(),
    )


def waiting() -> ColumnElement[bool]:
    return and_(AccessReviewEntry.answer.is_(None), still_held())


def entries_of(*columns) -> Select:
    """Of the reviews that are open."""
    return (
        select(*columns)
        .select_from(AccessReviewEntry)
        .join(AccessReviewList, AccessReviewList.id == AccessReviewEntry.list_id)
        .join(AccessReview, AccessReview.id == AccessReviewList.review_id)
        .where(AccessReview.finished_at.is_(None))
    )


# --- Who answers --------------------------------------------------------------


def _only_owner(user_id: uuid.UUID) -> ColumnElement[bool]:
    return (
        ~select(WorkspaceMember.id)
        .where(
            permissions.HAS_ACCESS,
            WorkspaceMember.workspace_id == AccessReview.workspace_id,
            WorkspaceMember.role == Role.OWNER,
            WorkspaceMember.user_id != user_id,
        )
        .correlate(AccessReview)
        .exists()
    )


def answerable(principal: Principal, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT id`` of the entries the principal answers for, as they are in the workspace now.

    An owner answers for everybody; who is responsible for a group for its people, but for who
    is responsible like them; who was given the administration of a project for its people.
    Nobody answers for themselves, but an owner who is the only one. A token for no one."""
    me = principal.user_id
    reached = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
    owned = select(reached.c.workspace_id).where(reached.c.role == Role.OWNER)
    projects = permissions.access_scope(principal, workspace_id=workspace_id).subquery()
    groups = select(GroupMember.group_id).where(
        GroupMember.user_id == me,
        GroupMember.is_responsible,
        access.not_ended(GroupMember.ends_at),
    )
    given = (
        select(ProjectMember.project_id)
        .join(projects, projects.c.project_id == ProjectMember.project_id)
        .where(
            ProjectMember.user_id == me,
            ProjectMember.role == Role.ADMIN,
            access.not_ended(ProjectMember.valid_until),
            projects.c.role.in_(_MANAGERS),
        )
    )
    someone_else = AccessReviewEntry.user_id != me
    kind, target = AccessReviewList.kind, AccessReviewList.target_id
    return entries_of(AccessReviewEntry.id).where(
        literal(principal.token_id is None),
        AccessReview.workspace_id.in_(select(reached.c.workspace_id)),
        or_(
            and_(AccessReview.workspace_id.in_(owned), or_(someone_else, _only_owner(me))),
            and_(
                someone_else,
                or_(
                    and_(
                        kind == ListKind.GROUP,
                        target.in_(groups),
                        ~_in_group(GroupMember.is_responsible),
                    ),
                    and_(kind == ListKind.PROJECT, target.in_(given)),
                ),
            ),
        ),
    )


async def _nearest(
    session: AsyncSession, review: AccessReview, of: Select
) -> dict[uuid.UUID, dict[uuid.UUID, str]]:
    """Of each list, who answers for it before the owners, with their names."""
    if review.stage >= OWNERS:
        return {}
    listed = select(AccessReviewList.id, AccessReviewList.target_id).where(
        AccessReviewList.id.in_(of)
    )
    groups = listed.where(AccessReviewList.kind == ListKind.GROUP).subquery()
    projects = listed.where(AccessReviewList.kind == ListKind.PROJECT).subquery()
    inside = permissions.workspace_members_with_access(review.workspace_id).with_only_columns(
        WorkspaceMember.user_id
    )
    found: dict[uuid.UUID, dict[uuid.UUID, str]] = defaultdict(dict)
    for stmt in (
        select(groups.c.id, User.id, User.name)
        .join(GroupMember, GroupMember.group_id == groups.c.target_id)
        .join(User, User.id == GroupMember.user_id)
        .where(GroupMember.is_responsible, access.not_ended(GroupMember.ends_at)),
        select(projects.c.id, User.id, User.name)
        .join(ProjectMember, ProjectMember.project_id == projects.c.target_id)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.role == Role.ADMIN, access.not_ended(ProjectMember.valid_until)),
    ):
        for list_id, user_id, name in await session.execute(
            stmt.where(User.id.in_(inside)).order_by(User.name, User.id)
        ):
            found[list_id][user_id] = name
    return found


@dataclass
class Awaited:
    #: Of each entry nobody answered, who has to.
    people: dict[uuid.UUID, Collection[uuid.UUID]] = field(default_factory=dict)
    #: Of each list, the names of those who have to and are not there as owners.
    names: dict[uuid.UUID, list[str]] = field(default_factory=lambda: defaultdict(list))


def lists_in(review: AccessReview) -> Select:
    return select(AccessReviewList.id).where(AccessReviewList.review_id == review.id)


async def awaited(session: AsyncSession, review: AccessReview, of: Select) -> Awaited:
    """Who has to answer in the lists ``of``, now."""
    nearest = await _nearest(session, review, of)
    owners = set(
        await session.scalars(
            permissions.workspace_members_with_access(review.workspace_id).where(
                WorkspaceMember.role == Role.OWNER
            )
        )
    )
    found = Awaited()
    for entry_id, list_id, user_id, responsible in await session.execute(
        entries_of(
            AccessReviewEntry.id,
            AccessReviewList.id,
            AccessReviewEntry.user_id,
            and_(AccessReviewList.kind == ListKind.GROUP, _in_group(GroupMember.is_responsible)),
        ).where(AccessReviewList.id.in_(of), waiting())
    ):
        near = {} if responsible else nearest.get(list_id, {})
        able = {other: name for other, name in near.items() if other != user_id}
        known = found.names[list_id]
        known.extend(name for name in able.values() if name not in known)
        found.people[entry_id] = able.keys() or (owners - {user_id}) or owners
    return found


# --- What is written down -----------------------------------------------------


async def write_down(session: AsyncSession, review: AccessReview) -> None:
    """Who has what as the review starts. Who is suspended has nothing, and is left out."""
    workspace = await session.get_one(Workspace, review.workspace_id)
    zone = ends.zone_of(workspace)
    inside = permissions.workspace_members_with_access(workspace.id).with_only_columns(
        WorkspaceMember.user_id
    )
    groups = (
        select(
            literal(ListKind.GROUP.value),
            Group.id,
            func.coalesce(Group.title, Group.name),
            GroupMember.is_responsible,
            GroupMember.ends_at,
            User,
            WorkspaceMember,
        )
        .select_from(Group)
        .join(GroupMember, GroupMember.group_id == Group.id)
        .where(Group.workspace_id == workspace.id, access.not_ended(GroupMember.ends_at))
        .join(User, User.id == GroupMember.user_id)
    )
    projects = (
        select(
            literal(ListKind.PROJECT.value),
            Project.id,
            Project.name,
            ProjectMember.given_role,
            ProjectMember.ends_at,
            User,
            WorkspaceMember,
        )
        .select_from(Project)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(
            Project.workspace_id == workspace.id,
            Project.visibility == ProjectVisibility.PRIVATE,
            Project.trashed_at.is_(None),
            access.added_by_hand(),
        )
        .join(User, User.id == ProjectMember.user_id)
    )
    admins = (
        select(
            literal(ListKind.ADMINS.value),
            WorkspaceMember.workspace_id,
            literal(workspace.name),
            WorkspaceMember.role,
            WorkspaceMember.ends_at,
            User,
            WorkspaceMember,
        )
        .select_from(WorkspaceMember)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(or_(WorkspaceMember.role.in_(_MANAGERS), _HAS_DUTIES))
    )
    in_workspace = and_(
        WorkspaceMember.workspace_id == workspace.id, WorkspaceMember.user_id == User.id
    )
    lists: dict[tuple[str, uuid.UUID], AccessReviewList] = {}
    rows = []
    for stmt in (
        admins,
        groups.join(WorkspaceMember, in_workspace),
        projects.join(WorkspaceMember, in_workspace),
    ):
        stmt = stmt.where(WorkspaceMember.workspace_id == workspace.id, User.id.in_(inside))
        for kind, target_id, name, what, ends_at, user, member in await session.execute(stmt):
            if (kind, target_id) not in lists:
                lists[kind, target_id] = AccessReviewList(
                    review_id=review.id, kind=ListKind(kind), target_id=target_id, name=name
                )
            rows.append(((kind, target_id), _held(kind, what, member), ends_at, user, member))
    session.add_all(lists.values())
    await session.flush()
    session.add_all(
        AccessReviewEntry(
            list_id=lists[key].id,
            user_id=user.id,
            name=user.name,
            email=user.email,
            is_external=member.is_external,
            holds=holds,
            ends_on=ends.last_day(ends_at, zone),
        )
        for key, holds, ends_at, user, member in rows
    )
    await session.flush()


def _held(kind: str, what: object, member: WorkspaceMember) -> list[str]:
    if kind == ListKind.GROUP:
        return [RESPONSIBLE] if what else []
    if kind == ListKind.PROJECT:
        # Without a role of their own there, they have the one of the workspace.
        return [str(what or member.role)]
    if member.role in _MANAGERS:
        return [str(what)]
    return sorted(member.duties)


# --- What is shown ------------------------------------------------------------


class ReviewPerson(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    name: str
    is_external: bool
    holds: list[str] = Field(
        description="As the review started. Of a project the role, of the workspace the role or "
        "the duties, of a group `responsible` or nothing."
    )
    ends_on: date | None
    answer: Answer | None
    answered_by: str | None
    is_there: bool = Field(description="False: they lost it since the review started.")
    is_yours: bool = Field(description="Waits for the caller, now.")
    can_answer: bool
    can_remove: bool


class ReviewList(BaseModel):
    id: uuid.UUID
    kind: ListKind
    target_id: uuid.UUID
    name: str
    waiting_for: list[str] = Field(
        description="Who has to answer. Empty when nobody has to, or the owners do."
    )
    is_yours: bool = Field(description="The caller is among those who have to answer now.")
    in_trash: bool = Field(description="A project in the trash: nobody opens it.")
    people: list[ReviewPerson]


async def lists_of(
    session: AsyncSession, principal: Principal, caller: WorkspaceAccess, review: AccessReview
) -> list[ReviewList]:
    """The lists the caller answers for, whole: an owner reads all."""
    answers = answerable(principal, caller.workspace_id)
    of = lists_in(review)
    if caller.role is not Role.OWNER:
        of = of.where(
            AccessReviewList.id.in_(
                select(AccessReviewEntry.list_id).where(AccessReviewEntry.id.in_(answers))
            )
        )
    mine = set(await session.scalars(answers))
    waited = await awaited(session, review, of)
    me = principal.user_id
    found: dict[uuid.UUID, ReviewList] = {}
    titles = await _names_now(session, of)
    for listed, entry, there, trashed in await session.execute(
        entries_of(AccessReviewList, AccessReviewEntry, still_held(), in_trash())
        .where(AccessReviewList.id.in_(of))
        .order_by(func.lower(AccessReviewList.name), AccessReviewList.id)
        .order_by(func.lower(AccessReviewEntry.name), AccessReviewEntry.id)
    ):
        out = found.setdefault(
            listed.id,
            ReviewList(
                id=listed.id,
                kind=listed.kind,
                target_id=listed.target_id,
                name=titles.get(listed.target_id, listed.name),
                waiting_for=waited.names.get(listed.id, []),
                is_yours=False,
                in_trash=trashed,
                people=[],
            ),
        )
        can = entry.id in mine and there and entry.answer is not Answer.REMOVE
        is_yours = me in waited.people.get(entry.id, ())
        out.is_yours = out.is_yours or is_yours
        out.people.append(
            ReviewPerson(
                id=entry.id,
                user_id=entry.user_id,
                name=entry.name,
                is_external=entry.is_external,
                holds=entry.holds,
                ends_on=entry.ends_on,
                answer=entry.answer,
                answered_by=entry.answered_by,
                is_there=there,
                is_yours=is_yours,
                can_answer=can,
                can_remove=can and entry.user_id != me,
            )
        )
    order = list(ListKind)
    return sorted(found.values(), key=lambda out: (not out.is_yours, -order.index(out.kind)))


async def _names_now(session: AsyncSession, of: Select) -> dict[uuid.UUID, str]:
    targets: Collection[uuid.UUID] = set(
        await session.scalars(select(AccessReviewList.target_id).where(AccessReviewList.id.in_(of)))
    )
    names = {}
    for model, name in ((Group, func.coalesce(Group.title, Group.name)), (Project, Project.name)):
        found = await session.execute(select(model.id, name).where(model.id.in_(targets)))
        names |= dict(found.tuples().all())
    return names
