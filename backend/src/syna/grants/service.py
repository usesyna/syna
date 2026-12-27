"""Sharing a page with one person, and what each person was given.

Who may share, from a browser session only:

* with a guest, whoever the workspace setting ``guests`` lets bring guests in: its admins, and
  with ``managers`` also the admins of the project and who wrote the page while an editor;
* a database with a member who does not have its project: the admins of the project, and who
  made the database while an editor.

Whoever may share takes back what was shared, and an admin of the project always can.

A grant opens a page while all of this holds, read again at every request: the membership is
active (with two-step verification when the workspace requires it), the grant has not expired,
the page is where it was shared, not in the trash and not private, and its level is within the
clearance of the person and of who shared it, as they were then and as they are now. When who
shared it does not read it any more, the grant stops until somebody who may share it saves it
again. A page made private is not shared any more: opened again, it is shared anew.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import Select, and_, case, delete, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, permissions, realtime
from syna.audiences.models import Audience
from syna.auth.models import User, avatar_url
from syna.databases.models import Database
from syna.db import matches_ids
from syna.errors import ApiError
from syna.grants.models import GrantAccess, PageGrant
from syna.grants.schemas import (
    AccessReason,
    GrantCandidate,
    GrantOut,
    GrantVia,
    PageAccessList,
    PageGrantWrite,
    PersonWithAccess,
    SharedPage,
    WorkspaceGrant,
)
from syna.messaging.guests import may_bring_guests
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.pages.service import PageAccess
from syna.permissions import Principal, Role
from syna.workspaces import people as people_of
from syna.workspaces.models import (
    Project,
    ProjectVisibility,
    WorkspaceMember,
)

# What can be shared with one person: the kinds a public link shows on their own.
SHAREABLE = frozenset({PageKind.DOC, PageKind.DATABASE})


def _error(code_: int, code: str, detail: str) -> ApiError:
    return ApiError(code_, code, detail)


def not_found() -> ApiError:
    return _error(status.HTTP_404_NOT_FOUND, "page_grant.not_found", "Not found")


# --- What a person was given ------------------------------------------------


@dataclass(frozen=True, slots=True)
class Held:
    """A grant that opens its page to the caller now."""

    id: uuid.UUID
    page_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    kind: PageKind
    title: str
    icon: str | None
    access: GrantAccess
    include_inside: bool
    expires_at: datetime | None
    # The highest level it shows, whatever is inside.
    ceiling: int
    is_guest: bool


def _sharer():
    """The clearance with which who shared the page reads it now; NULL when they do not."""
    return permissions.clearance_in_project(
        PageGrant.created_by_id, PageGrant.workspace_id, Page.project_id
    )


def _running() -> list:
    return [
        or_(PageGrant.expires_at.is_(None), PageGrant.expires_at > func.clock_timestamp()),
        Page.workspace_id == PageGrant.workspace_id,
        Page.trashed_at.is_(None),
        Page.audience_id.is_(None),
        Page.kind.in_(SHAREABLE),
        permissions.active_project(Page.project_id),
        ~dependencies.has_inputs(Page.id),
    ]


def _held(principal: Principal) -> Select:
    """The one place that decides what was shared with the caller. Never for a token."""
    scope = permissions.workspace_scope(principal, guests=True).subquery()
    sharer = _sharer()
    ceiling = func.least(scope.c.clearance_rank, PageGrant.max_level_rank, sharer)
    return (
        select(
            PageGrant.id,
            PageGrant.page_id,
            PageGrant.workspace_id,
            Page.project_id,
            Page.kind,
            Page.title,
            Page.icon,
            PageGrant.access,
            PageGrant.include_inside,
            PageGrant.expires_at,
            ceiling.label("ceiling"),
            (scope.c.role == Role.GUEST).label("is_guest"),
        )
        .join(Page, Page.id == PageGrant.page_id)
        .join(scope, scope.c.workspace_id == PageGrant.workspace_id)
        .where(
            literal(principal.token_id is None),
            PageGrant.user_id == principal.user_id,
            *_running(),
            Page.level_rank <= ceiling,
            # LEAST leaves NULL out: without access of who shared it, nothing is open.
            sharer.is_not(None),
        )
    )


async def held(session: AsyncSession, principal: Principal, grant_id: uuid.UUID) -> Held | None:
    row = (await session.execute(_held(principal).where(PageGrant.id == grant_id))).one_or_none()
    return Held(*row) if row is not None else None


async def shared_with_me(session: AsyncSession, principal: Principal) -> list[SharedPage]:
    """What was shared with the caller, without what their own projects show them already."""
    rows = [
        Held(*row)
        for row in await session.execute(_held(principal).order_by(Page.title, PageGrant.id))
    ]
    readable = await _readable(session, principal, {row.page_id for row in rows})
    return [
        SharedPage(
            id=row.id,
            page_id=row.page_id,
            workspace_id=row.workspace_id,
            title=row.title,
            icon=row.icon,
            kind=row.kind,
            can_comment=row.access.allows(GrantAccess.COMMENT),
            expires_at=row.expires_at,
        )
        for row in rows
        if row.page_id not in readable
    ]


async def _readable(
    session: AsyncSession, principal: Principal, page_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    if not page_ids:
        return set()
    return set(
        await session.scalars(
            pages.visible_pages(principal)
            .with_only_columns(Page.id)
            .where(Page.id.in_(page_ids), Page.trashed_at.is_(None))
        )
    )


# --- Who may share ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CanShare:
    guests: bool
    members: bool
    # Taking back only: what was shared stays removable when nobody may share any more.
    remove: bool


async def can_share(session: AsyncSession, found: PageAccess) -> CanShare:
    page, principal = found.page, found.principal
    if principal.token_id is not None:
        return CanShare(False, False, False)
    runs = found.access.role.at_least(Role.ADMIN) or (
        page.created_by_id == principal.user_id and found.access.role.at_least(Role.EDITOR)
    )
    guests = await may_bring_guests(
        session, page.workspace_id, principal.user_id, manages=bool(runs)
    )
    open_ = page.kind in SHAREABLE and page.audience_id is None and page.trashed_at is None
    members = runs and page.kind is PageKind.DATABASE
    return CanShare(
        guests=open_ and guests,
        members=open_ and members,
        remove=guests or members or found.access.role.at_least(Role.ADMIN),
    )


async def _ensure_shareable(session: AsyncSession, found: PageAccess) -> None:
    page = found.page
    if page.audience_id is not None:
        raise _error(
            status.HTTP_409_CONFLICT,
            "page_grant.private_page",
            "This page is kept for some people: it cannot be shared with others",
        )
    if page.kind not in SHAREABLE:
        raise _error(
            status.HTTP_409_CONFLICT,
            "page_grant.unsupported_kind",
            "Only pages and databases can be shared with single people",
        )
    if page.has_inserted_answer or await session.scalar(select(dependencies.has_inputs(page.id))):
        raise _error(
            status.HTTP_409_CONFLICT,
            "page_grant.source_audience",
            "This page holds content written from sources that only some people read",
        )


# --- Sharing and taking back ------------------------------------------------


async def share(
    session: AsyncSession, found: PageAccess, user_id: uuid.UUID, change: PageGrantWrite
) -> None:
    """Give the page to a person, or change what they were given."""
    permissions.ensure_browser_session(found.principal)
    # What the caller may do, and who reads the page, are read again once nobody can change
    # them: a page being raised, moved or closed is shared as it is afterwards.
    found = await pages.lock_for_sharing(session, found)
    page = found.page
    allowed = await can_share(session, found)
    member = await session.scalar(
        select(WorkspaceMember)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == page.workspace_id,
            WorkspaceMember.user_id == user_id,
            permissions.HAS_ACCESS,
        )
        .with_for_update(read=True, of=WorkspaceMember)
    )
    if not (allowed.guests or allowed.members):
        await _ensure_shareable(session, found)
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "page_grant.not_allowed",
            "You cannot share this page with single people",
        )
    await _ensure_shareable(session, found)
    if member is None:
        raise _error(
            status.HTTP_404_NOT_FOUND, "page_grant.unknown_person", "They are not in this workspace"
        )
    guest = member.role is Role.GUEST
    if not guest and page.kind is not PageKind.DATABASE:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "page_grant.guests_only",
            "A page is shared this way with guests only: add members to the project",
        )
    if not (allowed.guests if guest else allowed.members):
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "page_grant.not_allowed",
            "You cannot share this page with this person",
        )
    if not guest and await permissions.readers_of(
        session, page.workspace_id, page.project_id, page.level_rank, [user_id]
    ):
        raise _error(
            status.HTTP_409_CONFLICT, "page_grant.already_reads", "They already read this page"
        )
    clearance = member.clearance_rank
    if member.role is not Role.OWNER and clearance < page.level_rank:
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "page_grant.clearance",
            "The level of the page is above the clearance of this person",
        )
    if change.expires_at is not None and change.expires_at <= datetime.now(UTC):
        raise _error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "page_grant.expiry_past",
            "The expiry date is in the past",
        )
    before = await session.scalar(
        select(PageGrant.id).where(PageGrant.page_id == page.id, PageGrant.user_id == user_id)
    )
    values = {
        "workspace_id": page.workspace_id,
        "access": GrantAccess(change.access),
        "include_inside": change.include_inside,
        "max_level_rank": found.access.clearance_rank,
        "expires_at": change.expires_at,
        "created_by_id": found.principal.user_id,
    }
    await session.execute(
        insert(PageGrant)
        .values(page_id=page.id, user_id=user_id, **values)
        .on_conflict_do_update(
            index_elements=["page_id", "user_id"], set_={**values, "updated_at": func.now()}
        )
    )
    await events.emit(
        session,
        "page.share_with_person" if before is None else "page.change_person_access",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={
            "user_id": user_id,
            "email": await _email(session, user_id),
            "guest": guest,
            "access": change.access,
            "include_inside": change.include_inside,
            "expires_at": change.expires_at,
        },
    )
    await _tell(session, page.workspace_id, {user_id})


async def take_back(session: AsyncSession, found: PageAccess, user_id: uuid.UUID) -> None:
    permissions.ensure_browser_session(found.principal)
    if not (await can_share(session, found)).remove:
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "page_grant.not_allowed",
            "You cannot change who this page is shared with",
        )
    removed = await session.scalar(
        delete(PageGrant)
        .where(PageGrant.page_id == found.page.id, PageGrant.user_id == user_id)
        .returning(PageGrant.id)
    )
    if removed is None:
        raise not_found()
    await events.emit(
        session,
        "page.stop_sharing_with_person",
        workspace_id=found.page.workspace_id,
        target_type="page",
        target_id=found.page.id,
        metadata={"user_id": user_id, "email": await _email(session, user_id)},
    )
    await _tell(session, found.page.workspace_id, {user_id})


async def refuse_while_given(session: AsyncSession, page_id: uuid.UUID) -> None:
    """For ``syna.databases``: who was given the database, or a page in its rows, is taken off
    by a person first."""
    workspace_id = select(Page.workspace_id).where(Page.id == page_id).scalar_subquery()
    given = _above(select(PageGrant.page_id).where(PageGrant.workspace_id == workspace_id))
    if await session.scalar(select(given.c.start).where(given.c.id == page_id).limit(1)):
        raise _error(
            status.HTTP_409_CONFLICT,
            "page_grant.still_shared",
            "This database, or a page in its rows, is shared with people outside the project: "
            "remove them first",
        )


async def _email(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    return await session.scalar(select(User.email).where(User.id == user_id))


async def _tell(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> None:
    """Have what these people keep open read again now: it is closed if it no longer is theirs."""
    await realtime.publish_ephemeral(
        session,
        "access.changed",
        {"workspace_id": workspace_id},
        realtime.to_users(sorted(user_ids), workspace_id=workspace_id),
    )


def _above(page_ids: Collection[uuid.UUID] | Select):
    """``(start, id, depth)``: these pages and every page they are inside of."""
    tree = (
        select(Page.id.label("start"), Page.id, Page.parent_id, literal(0).label("depth"))
        .where(matches_ids(Page.id, page_ids))
        .cte("above", recursive=True)
    )
    parent = aliased(Page)
    return tree.union_all(
        select(tree.c.start, parent.id, parent.parent_id, tree.c.depth + 1).join(
            parent, parent.id == tree.c.parent_id
        )
    )


async def _on_page_change(session: AsyncSession, event: events.Event) -> None:
    """A page closed, moved or raised: who was given it, or a page around it, reads again."""
    ids = {uuid.UUID(str(i)) for i in event.payload.get("page_ids") or [] if i}
    if event.target_type != "page" or event.workspace_id is None or not event.target_id:
        return
    ids.add(uuid.UUID(str(event.target_id)))
    if event.action == "page.change_privacy" and event.metadata.get("private"):
        await _end(session, event.workspace_id)
    tree = _above(ids)
    people = set(
        await session.scalars(
            select(PageGrant.user_id)
            .where(PageGrant.workspace_id == event.workspace_id)
            .where(PageGrant.page_id.in_(select(tree.c.id)))
        )
    )
    if people:
        await _tell(session, event.workspace_id, people)


async def _end(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Take back what was given of pages now kept for some people, those inside included."""
    kept = list(
        await session.scalars(
            select(PageGrant.page_id)
            .join(Page, Page.id == PageGrant.page_id)
            .where(PageGrant.workspace_id == workspace_id, Page.audience_id.is_not(None))
        )
    )
    if not kept:
        return
    ended = (
        await session.execute(
            delete(PageGrant)
            .where(PageGrant.page_id.in_(kept))
            .returning(PageGrant.page_id, PageGrant.user_id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    for page_id, user_id in ended:
        await events.emit(
            session,
            "page.stop_sharing_with_person",
            workspace_id=workspace_id,
            target_type="page",
            target_id=page_id,
            metadata={"user_id": user_id, "email": await _email(session, user_id)},
        )
    if ended:
        await _tell(session, workspace_id, {user_id for _, user_id in ended})


async def given_on(
    session: AsyncSession, page_ids: Collection[uuid.UUID]
) -> list[tuple[uuid.UUID, str]]:
    """For ``syna.pages``: who was given one of these pages itself."""
    rows = await session.execute(
        select(User.id, User.name)
        .where(User.id.in_(select(PageGrant.user_id).where(PageGrant.page_id.in_(page_ids))))
        .order_by(User.name, User.id)
    )
    return [(row.id, row.name) for row in rows]


async def _on_sharer_change(session: AsyncSession, event: events.Event) -> None:
    """What a person shared follows what they read: who was given it reads again."""
    sharer = event.metadata.get("user_id") or (
        event.target_id if event.target_type == "user" else None
    )
    sharers = event.payload.get("access_user_ids") or ([uuid.UUID(str(sharer))] if sharer else [])
    if not sharers:
        return
    grants = await session.execute(
        select(PageGrant.workspace_id, PageGrant.user_id)
        .where(matches_ids(PageGrant.created_by_id, sharers))
        .distinct()
    )
    people: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for workspace_id, user_id in grants:
        if event.workspace_id in (None, workspace_id):
            people[workspace_id].add(user_id)
    for workspace_id, user_ids in people.items():
        await _tell(session, workspace_id, user_ids)


events.subscribe(
    _on_sharer_change,
    actions=[
        "member.change_access",
        "member.change_clearance",
        "member.change_projects",
        "member.change_role",
        "member.change_status",
        "member.remove",
        "project_member.add",
        "project_member.change_role",
        "project_member.remove",
        "user.deactivate",
    ],
)
events.subscribe(
    _on_page_change,
    actions=["page.trash", "page.move", "page.change_level", "page.change_privacy"],
)


# --- Who reads a page, and why ----------------------------------------------


def _grant_out(grant: PageGrant, *, stopped: bool, via: GrantVia | None = None) -> GrantOut:
    return GrantOut(
        id=grant.id,
        access="comment" if grant.access.allows(GrantAccess.COMMENT) else "read",
        include_inside=grant.include_inside,
        expires_at=grant.expires_at,
        expired=grant.expires_at is not None and grant.expires_at <= datetime.now(UTC),
        stopped=stopped,
        via=via,
    )


def _reason(row, open_project: bool, chosen: bool, by_database: bool) -> AccessReason:
    admin = row.role in (Role.OWNER, Role.ADMIN) and row.workspace_role in (Role.OWNER, Role.ADMIN)
    # The admins read what is kept by a database for some people, not a private page.
    if chosen and not (admin and by_database):
        return "chosen"
    if admin:
        return "workspace_admin"
    if row.added or not open_project:
        return "project"
    return "workspace"


async def people_with_access(session: AsyncSession, found: PageAccess) -> PageAccessList:
    """Everyone who reads the page now, each with the reason, then who it was shared with."""
    page = found.page
    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    rows = (
        await session.execute(
            select(
                User.id,
                User.name,
                User.avatar_key,
                overview.c.role,
                overview.c.added,
                WorkspaceMember.role.label("workspace_role"),
            )
            .join(overview, overview.c.user_id == User.id)
            .join(
                WorkspaceMember,
                and_(
                    WorkspaceMember.user_id == User.id,
                    WorkspaceMember.workspace_id == page.workspace_id,
                ),
            )
            .where(overview.c.project_id == page.project_id)
            .order_by(User.name, User.id)
        )
    ).all()
    readers = await permissions.readers_of(
        session, page.workspace_id, page.project_id, page.level_rank, {row.id for row in rows}
    )
    if page.audience_id is not None:
        readers &= await pages.audiences.list_audience_members(session, page.audience_id)
    by_database = page.audience_id is not None and bool(
        await session.scalar(select(Audience.row_id).where(Audience.id == page.audience_id))
    )
    visibility = await session.scalar(
        select(Project.visibility).where(Project.id == page.project_id)
    )
    people = [
        PersonWithAccess(
            user_id=row.id,
            name=row.name,
            avatar_url=avatar_url(row.id, row.avatar_key),
            external=False,
            reason=_reason(
                row,
                visibility is ProjectVisibility.WORKSPACE,
                page.audience_id is not None,
                by_database,
            ),
            role=row.role,
        )
        for row in rows
        if row.id in readers
    ]
    people += await _shared_with(session, found, readers)
    known = await people_of.seen(session, found.principal, page.workspace_id)
    told = [person for person in people if known is None or person.user_id in known]
    limited_to = await session.scalar(select(Database.restricted_to).where(Database.id == page.id))
    if limited_to is not None and known is not None:
        limited_to = [user_id for user_id in limited_to if uuid.UUID(str(user_id)) in known]
    allowed = await can_share(session, found)
    return PageAccessList(
        people=told,
        hidden_people=len(people) - len(told),
        can_share_with_guests=allowed.guests,
        can_share_with_members=allowed.members,
        can_remove=allowed.remove,
        limited_to=limited_to,
        can_limit=page.kind is PageKind.DATABASE
        and page.trashed_at is None
        and found.principal.token_id is None
        and found.access.role.at_least(Role.ADMIN),
    )


@dataclass(frozen=True, slots=True)
class _Cover:
    """A running grant of a page, or of one it is inside of, for somebody without its project."""

    grant: PageGrant
    name: str
    avatar_url: str | None
    role: Role
    ceiling: int
    # Who shared it does not read the page any more: the grant opens nothing.
    stopped: bool
    via: GrantVia | None


async def _covering(session: AsyncSession, page: Page) -> dict[uuid.UUID, list[_Cover]]:
    """Who the page was given to, whatever its level, with each grant that covers it: that of
    the nearest page first."""
    tree = _above([page.id])
    private = and_(Page.audience_id.is_not(None), Audience.row_id.is_(None)).label("private")
    path = {
        row.id: row
        for row in await session.execute(
            select(tree.c.id, tree.c.depth, Page.title, Page.kind, Page.level_rank, private)
            .join(Page, Page.id == tree.c.id)
            .outerjoin(Audience, Audience.id == Page.audience_id)
        )
    }
    # A private page, or one around it, is not shared any more; who reads a row is up to its rule.
    closed = min((row.depth for row in path.values() if row.private), default=len(path))
    member = _membership(PageGrant.user_id, PageGrant.workspace_id)
    active = permissions.workspace_members_with_access(page.workspace_id, guests=True).subquery()
    rows = await session.execute(
        select(
            PageGrant,
            User.name,
            User.avatar_key,
            WorkspaceMember.role,
            case(
                (WorkspaceMember.role == Role.OWNER, PageGrant.max_level_rank),
                else_=func.least(WorkspaceMember.clearance_rank, PageGrant.max_level_rank),
            ).label("ceiling"),
            permissions.clearance_in_project(
                PageGrant.created_by_id, PageGrant.workspace_id, literal(page.project_id)
            ).label("sharer"),
        )
        .join(User, User.id == PageGrant.user_id)
        .join(active, active.c.user_id == PageGrant.user_id)
        .join(WorkspaceMember, member)
        .where(
            PageGrant.workspace_id == page.workspace_id,
            PageGrant.page_id.in_([i for i, r in path.items() if r.depth < closed]),
        )
        .order_by(User.name, User.id)
    )
    covers: dict[uuid.UUID, list[tuple[int, _Cover]]] = defaultdict(list)
    for grant, name, avatar_key, role, ceiling, sharer in rows:
        above = path[grant.page_id]
        # The rows of a database go with it, one step down.
        with_rows = (
            above.depth == 1 and page.kind is PageKind.ROW and above.kind is PageKind.DATABASE
        )
        if above.depth and not grant.include_inside and not with_rows:
            continue
        via = GrantVia(page_id=grant.page_id, title=above.title) if above.depth else None
        cover = _Cover(
            grant=grant,
            name=name,
            avatar_url=avatar_url(grant.user_id, avatar_key),
            role=role,
            ceiling=ceiling if sharer is None else min(ceiling, sharer),
            stopped=sharer is None or sharer < above.level_rank,
            via=via,
        )
        covers[grant.user_id].append((above.depth, cover))
    return {
        user_id: [cover for _, cover in sorted(found, key=lambda one: one[0])]
        for user_id, found in covers.items()
    }


def _membership(user_id, workspace_id):
    return and_(WorkspaceMember.user_id == user_id, WorkspaceMember.workspace_id == workspace_id)


async def given_to(session: AsyncSession, page_id: uuid.UUID) -> list[pages.Given]:
    """For ``syna.pages``: who reads the page, or would at a lower level, without its project."""
    page = await session.get(Page, page_id)
    covers = await _covering(session, page) if page is not None else {}
    if page is None or not covers:
        return []
    readers = await permissions.readers_of(
        session, page.workspace_id, page.project_id, 0, set(covers)
    )
    now = datetime.now(UTC)
    given = []
    for user_id, found in covers.items():
        running = [
            cover
            for cover in found
            if not cover.stopped
            and (cover.grant.expires_at is None or cover.grant.expires_at > now)
        ]
        if user_id in readers or not running:
            continue
        # They read what any of the grants shows them.
        inside = [cover.ceiling for cover in running if cover.grant.include_inside]
        given.append(
            pages.Given(
                user_id=user_id,
                name=running[0].name,
                role=running[0].role,
                ceiling=max(cover.ceiling for cover in running),
                inside=max(inside, default=None),
            )
        )
    return given


async def _shared_with(
    session: AsyncSession, found: PageAccess, readers: set[uuid.UUID]
) -> list[PersonWithAccess]:
    """Who the page was given to and can read it, grants that expired or stopped included."""
    page = found.page
    covers = []
    for user_id, found_covers in (await _covering(session, page)).items():
        opens = [
            cover for cover in found_covers if cover.stopped or cover.ceiling >= page.level_rank
        ]
        if opens and user_id not in readers:
            covers.append(opens[0])
    if page.audience_id is not None:
        # A row kept for some people, or a page inside it: only who the rule gives it to.
        named = await pages.audiences.list_audience_members(session, page.audience_id)
        covers = [cover for cover in covers if cover.grant.user_id in named]
    return [
        PersonWithAccess(
            user_id=cover.grant.user_id,
            name=cover.name,
            avatar_url=cover.avatar_url,
            external=cover.role is Role.GUEST,
            reason="shared",
            role=None,
            grant=_grant_out(cover.grant, stopped=cover.stopped, via=cover.via),
        )
        for cover in covers
    ]


async def candidates(session: AsyncSession, found: PageAccess) -> list[GrantCandidate]:
    """The people the caller may share the page with: guests, and for a database the members
    who do not read it."""
    allowed = await can_share(session, found)
    page = found.page
    if not (allowed.guests or allowed.members):
        return []
    given = select(PageGrant.user_id).where(
        PageGrant.page_id == page.id, PageGrant.workspace_id == page.workspace_id
    )
    known = await people_of.seen(session, found.principal, page.workspace_id)
    kinds = []
    if allowed.guests:
        kinds.append(WorkspaceMember.role == Role.GUEST)
    if allowed.members:
        overview = permissions.workspace_access_overview(page.workspace_id).subquery()
        kinds.append(
            and_(
                WorkspaceMember.role != Role.GUEST,
                WorkspaceMember.user_id.not_in(
                    select(overview.c.user_id).where(overview.c.project_id == page.project_id)
                ),
            )
        )
    rows = await session.execute(
        select(
            User.id,
            User.name,
            User.avatar_key,
            WorkspaceMember.role,
            WorkspaceMember.clearance_rank,
        )
        .join(User, User.id == WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == page.workspace_id,
            permissions.HAS_ACCESS,
            WorkspaceMember.user_id.not_in(given),
            people_of.among(WorkspaceMember.user_id, known),
            or_(*kinds),
        )
        .order_by(User.name, User.id)
    )
    return [
        GrantCandidate(
            user_id=row.id,
            name=row.name,
            avatar_url=avatar_url(row.id, row.avatar_key),
            external=row.role is Role.GUEST,
            cleared=row.clearance_rank >= page.level_rank,
        )
        for row in rows
    ]


async def workspace_grants(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[WorkspaceGrant]:
    """What was shared with single people in the workspace, for its admins: only the pages the
    caller can open themselves."""
    readable = (
        pages.visible_pages(principal)
        .with_only_columns(Page.id)
        .where(Page.workspace_id == workspace_id, Page.trashed_at.is_(None))
    )
    rows = await session.execute(
        select(
            PageGrant,
            Page.title,
            Page.icon,
            Page.kind,
            Page.project_id,
            func.coalesce(_sharer() < Page.level_rank, True).label("stopped"),
        )
        .join(Page, Page.id == PageGrant.page_id)
        .where(PageGrant.workspace_id == workspace_id, Page.id.in_(readable))
        .order_by(Page.title, PageGrant.id)
    )
    return [
        WorkspaceGrant(
            user_id=grant.user_id,
            page_id=grant.page_id,
            project_id=project_id,
            title=title,
            icon=icon,
            kind=kind,
            grant=_grant_out(grant, stopped=stopped),
        )
        for grant, title, icon, kind, project_id, stopped in rows
    ]
