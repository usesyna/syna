"""Pages: the tree, confidentiality levels, trash, revisions and stored content.

Functions add and flush; the caller commits. Who may read or change a page is
decided by ``syna.permissions``: every query that returns pages joins the
access scope of the caller through :func:`visible_pages`.

The tree keeps two invariants, under a lock on the project so that concurrent
changes cannot break them: a page lives in the project of its parent, and it is
at least as confidential as its parent. Everyone who can open a page can
therefore open all its ancestors.

Whiteboards (``syna.whiteboards``) may sit under a page as leaves of the tree,
with the same two invariants. What happens to a page happens to the whiteboards
under its subtree in the same statements (trash, restore, level raises, moves
through the foreign key); the events carry their ids in ``whiteboard_ids`` so
that the whiteboards domain brings their mirrors, images and realtime rooms in
step, and deletes the ones a purge detached.
"""

import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import (
    CTE,
    ColumnElement,
    Row,
    Select,
    Text,
    and_,
    cast,
    delete,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, undefer, undefer_group, with_expression

from syna import events, permissions
from syna.audiences import service as audiences
from syna.audiences.models import Audience, AudienceMember
from syna.audit import router as audit
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.change_history import changed as history_changed
from syna.config import get_settings
from syna.db import has_change_writers, matches_ids
from syna.errors import ApiError
from syna.files.models import MemoryFile
from syna.memory import access as memory_access
from syna.memory import service as memory
from syna.memory.content import Provenance
from syna.memory.models import MemoryItem, MemoryKind, ReviewStatus
from syna.pages import dependencies, display, document, locking, verification
from syna.pages.models import (
    COVER_KINDS,
    PRIVATE_PAGE_KINDS,
    ChangeWriter,
    Page,
    PageContributor,
    PageKind,
    PageRevision,
    PageRevisionAgent,
    PageRevisionKind,
)
from syna.pages.move_history import Location, MoveHistory, siblings
from syna.pages.move_history import changed as move_history_changed
from syna.pages.schemas import (
    PageAudienceMember,
    PageBreadcrumb,
    PageCover,
    PageDisplayOverride,
    PageDisplayOverrides,
    PageLevelChange,
    PageNode,
    PageOrigin,
    PageOut,
    PageRevisionOut,
    RevisionChangeAuthor,
    TrashedPage,
    WhiteboardNode,
    cover_of,
)
from syna.permissions import Principal, ProjectAccess
from syna.sites.models import PublicSite
from syna.storage import service as storage
from syna.storage.download import INLINE_TYPES
from syna.storage.models import LISTED_PURPOSES, Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.workspaces import hold, people
from syna.workspaces.models import ConfidentialityLevel, Project, Role
from syna.workspaces.schemas import AudienceGain, ContentMoveChange, StayingFile
from syna.workspaces.service import (
    ensure_level_exists,
    ensure_widening_confirmed,
    move_change,
)

# How long a page stays in the trash before `purge_expired_trash` deletes it.
TRASH_RETENTION = timedelta(days=get_settings().trash_retention_days)
# While a page is edited, the state it had is kept as a revision at most this often.
AUTO_REVISION_INTERVAL = timedelta(minutes=10)
# Every page takes its place in the memory and in the search along: about a minute for these,
# with both projects waiting.
MAX_PAGES_TO_ANOTHER_PROJECT = 3000


# Set by ``syna.sharing``: whether a page is published with a public link, for the
# level-change preview. Pages do not depend on sharing.
public_link_lookup: Callable[[AsyncSession, uuid.UUID], Awaitable[bool]] | None = None


@dataclass(frozen=True, slots=True)
class Given:
    """A person a page was shared with on its own, or with a page it is inside of."""

    user_id: uuid.UUID
    name: str
    role: Role
    # The highest level they read of it.
    ceiling: int
    # The highest level they read of the pages inside it; None when they read none.
    inside: int | None


# Set by ``syna.grants``: the people without its project a page was shared with, whatever its
# level, for what is said before a change lets them read more.
given_lookup: Callable[[AsyncSession, uuid.UUID], Awaitable[list[Given]]] | None = None


# Set by ``syna.grants`` too: ``(id, name)`` of who was given one of these pages itself. When it
# becomes private the grant ends (``page.change_privacy``).
given_on_lookup: (
    Callable[[AsyncSession, Collection[uuid.UUID]], Awaitable[list[tuple[uuid.UUID, str]]]] | None
) = None


async def _given(session: AsyncSession, page_id: uuid.UUID | None) -> list[Given]:
    return await given_lookup(session, page_id) if given_lookup and page_id else []


async def _shared_by_moving(
    session: AsyncSession, page: Page, parent: Page | None, project_id: uuid.UUID
) -> ContentMoveChange | None:
    """Who reads the page, or those inside it, only because it goes inside one that was
    shared with them."""
    if parent is None:
        return None
    now = {given.user_id: given for given in await _given(session, page.id)}
    level = max(page.level_rank, parent.level_rank)
    has_inside = await session.scalar(select(exists().where(Page.parent_id == page.id)))

    def reads_already(given: Given) -> bool:
        before = now.get(given.user_id)
        if before is None or before.ceiling < level:
            return False
        return not has_inside or (before.inside is not None and before.inside >= given.inside)

    gained = Counter(
        (given.role, given.inside)
        for given in await _given(session, parent.id)
        if given.inside is not None and given.inside >= level and not reads_already(given)
    )
    if not gained:
        return None
    return ContentMoveChange(
        from_project_id=page.project_id,
        to_project_id=project_id,
        items=await session.scalar(select(func.count()).select_from(_subtree(page.id))) or 1,
        gained_total=gained.total(),
        gained_access=[
            AudienceGain(role=role, clearance_rank=rank, count=count)
            for (role, rank), count in sorted(gained.items())
        ],
        widening=True,
    )


@dataclass(frozen=True, slots=True)
class PageAccess:
    """A page the caller can open, with the caller's role and clearance in its project."""

    page: Page
    access: ProjectAccess
    has_children: bool
    principal: Principal


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail)


# --- Reading ----------------------------------------------------------------


def readable_parent(principal, scope, parent_column):
    parent = aliased(Page)
    return (
        select(parent.id)
        .where(
            parent.id == parent_column,
            permissions.content_visible(
                principal,
                scope,
                parent.project_id,
                parent.level_rank,
                audience_id=parent.audience_id,
            ),
        )
        .correlate(parent_column.class_, scope)
        .scalar_subquery()
    )


def visible_pages(principal: Principal, *, project_id: uuid.UUID | None = None) -> Select:
    """``SELECT Page, role, clearance_rank, has_children`` for the pages the caller can open.

    Trashed pages are included: filter on ``Page.trashed_at``. ``has_children``
    only counts children the caller can open, so it never reveals a hidden one.
    """
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    parent_id = readable_parent(principal, scope, Page.parent_id)
    child = aliased(Page)
    has_children = or_(
        exists().where(
            child.parent_id == Page.id,
            child.trashed_at.is_(None),
            permissions.content_visible(
                principal, scope, child.project_id, child.level_rank, audience_id=child.audience_id
            ),
        ),
        exists().where(
            Whiteboard.parent_page_id == Page.id,
            Whiteboard.trashed_at.is_(None),
            permissions.content_visible(
                principal, scope, Whiteboard.project_id, Whiteboard.level_rank
            ),
        ),
    )
    return (
        select(Page, scope.c.role, scope.c.clearance_rank, has_children.label("has_children"))
        .options(with_expression(Page.readable_parent_id, parent_id))
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
    )


async def find_page(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> PageAccess | None:
    row = (
        await session.execute(
            visible_pages(principal)
            .where(Page.id == page_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        return None
    page: Page = row.Page
    access = ProjectAccess(
        principal.user_id, page.workspace_id, page.project_id, row.role, row.clearance_rank
    )
    return PageAccess(page, access, row.has_children, principal)


async def get_page(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    in_trash: bool | None = None,
) -> PageAccess:
    """The page, or 404 when the caller cannot open it (its existence is not revealed).

    ``in_trash`` requires the page to be in the trash, or not to be.
    """
    found = await find_page(session, principal, page_id)
    if found is None:
        raise _not_found("Page not found")
    permissions.ensure_role(found.access, minimum)
    if in_trash is False and found.page.trashed_at is not None:
        raise _conflict("This page is in the trash")
    if in_trash is True and found.page.trashed_at is None:
        raise _conflict("This page is not in the trash")
    return found


def _node(page: Page, has_children: bool) -> dict[str, Any]:
    return {
        "id": page.id,
        "private": page.audience_id is not None,
        "project_id": page.project_id,
        "parent_id": page.readable_parent_id,
        "kind": page.kind,
        "title": page.title,
        "icon": page.icon,
        "level_rank": page.level_rank,
        "has_children": has_children,
        "updated_at": page.updated_at,
    }


async def list_children(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    whiteboards: bool = False,
) -> list[PageNode | WhiteboardNode]:
    """The pages under a parent, or at the root, that the caller can open.

    With ``whiteboards``, a parent page also lists the whiteboards under it that
    the caller can open, in the order of the children. Whiteboards at the top
    level of the project are not in the tree.
    """
    rows = await session.execute(
        visible_pages(principal, project_id=project_id)
        .where(Page.parent_id.is_not_distinct_from(parent_id), Page.trashed_at.is_(None))
        .order_by(Page.position, Page.id)
    )
    nodes: list[tuple[int, uuid.UUID, PageNode | WhiteboardNode]] = [
        (row.Page.position, row.Page.id, PageNode(**_node(row.Page, row.has_children)))
        for row in rows
    ]
    if whiteboards and parent_id is not None:
        scope = permissions.access_scope_cte(principal, project_id=project_id)
        boards = await session.scalars(
            select(Whiteboard)
            .options(undefer(Whiteboard.icon))
            .join(
                scope,
                permissions.content_visible(
                    principal, scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            )
            .where(
                Whiteboard.project_id == project_id,
                Whiteboard.parent_page_id == parent_id,
                Whiteboard.trashed_at.is_(None),
            )
        )
        nodes.extend((board.position, board.id, whiteboard_node(board)) for board in boards)
        nodes.sort(key=lambda node: (node[0], node[1]))
    return [node for _, _, node in nodes]


def whiteboard_node(board: Whiteboard) -> WhiteboardNode:
    assert board.parent_page_id is not None
    return WhiteboardNode(
        id=board.id,
        project_id=board.project_id,
        parent_id=board.parent_page_id,
        title=board.title,
        icon=board.icon,
        level_rank=board.level_rank,
        has_preview=board.preview_type is not None,
        version=board.version,
        updated_at=board.updated_at,
    )


async def breadcrumbs(
    session: AsyncSession, principal: Principal, page: Page
) -> list[PageBreadcrumb]:
    """The ancestors of a page, from the root down."""
    if page.parent_id is None:
        return []
    return await path_to(session, principal, page.project_id, page.parent_id)


async def path_to(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, page_id: uuid.UUID
) -> list[PageBreadcrumb]:
    """A page and its ancestors that the caller can open, from the root down.

    The breadcrumbs of what sits under that page (a sub-page or a whiteboard).
    """
    paths = await paths_to(session, principal, {(project_id, page_id)})
    return paths.get(page_id, [])


async def paths_to(
    session: AsyncSession, principal: Principal, parents: set[tuple[uuid.UUID, uuid.UUID]]
) -> dict[uuid.UUID, list[PageBreadcrumb]]:
    """Resolve several breadcrumb trails with one scoped ancestor walk."""
    if not parents:
        return {}
    ancestors = (
        select(
            Page.id.label("start"),
            Page.id,
            Page.parent_id,
            Page.project_id,
            literal(0).label("depth"),
        )
        .where(tuple_(Page.project_id, Page.id).in_(parents))
        .cte("ancestors", recursive=True)
    )
    parent = aliased(Page)
    ancestors = ancestors.union_all(
        select(
            ancestors.c.start, parent.id, parent.parent_id, parent.project_id, ancestors.c.depth + 1
        ).join_from(
            ancestors,
            parent,
            and_(parent.id == ancestors.c.parent_id, parent.project_id == ancestors.c.project_id),
        )
    )
    scope = permissions.access_scope_cte(principal)
    rows = await session.execute(
        select(ancestors.c.start, Page.id, Page.title, Page.icon)
        .join_from(ancestors, Page, ancestors.c.id == Page.id)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(Page.trashed_at.is_(None))
        .order_by(ancestors.c.depth.desc())
    )
    paths: dict[uuid.UUID, list[PageBreadcrumb]] = {}
    for row in rows:
        paths.setdefault(row.start, []).append(
            PageBreadcrumb(id=row.id, title=row.title, icon=row.icon)
        )
    return paths


def cover_out(page: Page) -> PageCover | None:
    """The cover of a page as the API shows it."""
    return cover_of(page.cover_attachment_id, page.cover_token, page.cover_offset)


async def page_out(session: AsyncSession, principal: Principal, page_id: uuid.UUID) -> PageOut:
    """The page as the API returns it, read again so that it reflects the last change."""
    found = await get_page(session, principal, page_id)
    page = found.page
    effective, defaults, overrides = await display.resolve(session, page)
    locked_at, locked_by_id, origin = (
        await session.execute(
            select(Page.locked_at, Page.locked_by_id, Page.origin).where(Page.id == page.id)
        )
    ).one()
    return PageOut(
        **_node(page, found.has_children),
        workspace_id=page.workspace_id,
        version=page.version,
        created_by_id=page.created_by_id,
        updated_by_id=page.updated_by_id,
        origin=_origin(page, origin),
        created_at=page.created_at,
        trashed_at=page.trashed_at,
        locked_at=locked_at,
        locked_by_id=locked_by_id,
        breadcrumbs=await breadcrumbs(session, principal, page),
        role=found.access.role,
        **effective.model_dump(),
        display_defaults=defaults,
        display_overrides=overrides,
        cover=cover_out(page),
        verification=await verification.details(session, found),
    )


def _origin(page: Page, origin: Mapping[str, Any] | None) -> PageOrigin | None:
    """The names of the source, each while nobody of here is in its place."""
    names = {
        "author": (origin or {}).get("author") if page.created_by_id is None else None,
        "editor": (origin or {}).get("editor") if page.updated_by_id is None else None,
    }
    return PageOrigin(**names) if any(names.values()) else None


async def display_overrides(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    *,
    offset: int,
    limit: int,
) -> PageDisplayOverrides:
    scope = permissions.access_scope_cte(
        principal, workspace_id=workspace_id, project_id=project_id
    )
    visible = (
        select(Page.id, Page.project_id, Page.title, Page.kind, Page.icon)
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(
            Page.trashed_at.is_(None),
            or_(*(getattr(Page, field).is_not(None) for field in display.FIELDS)),
        )
        .cte("visible_overrides")
    )
    # Count and list from the same snapshot, including when the requested slice is now empty.
    total = select(func.count()).select_from(visible).scalar_subquery()
    batch = (
        select(visible)
        .order_by(visible.c.title, visible.c.id)
        .offset(offset)
        .limit(limit)
        .subquery()
    )
    count = select(total.label("total")).subquery()
    rows = (
        await session.execute(
            select(count.c.total, *batch.c)
            .select_from(count)
            .outerjoin(batch, literal(True))
            .order_by(batch.c.title, batch.c.id)
        )
    ).all()
    return PageDisplayOverrides(
        total=rows[0].total,
        pages=[
            PageDisplayOverride.model_validate(row, from_attributes=True) for row in rows if row.id
        ],
    )


# --- The tree ---------------------------------------------------------------


def _subtree(root_id: uuid.UUID, *descendant_conditions: Any) -> CTE:
    """Ids of a page and of all its descendants, trashed or not."""
    tree = select(Page.id).where(Page.id == root_id).cte("subtree", recursive=True)
    return tree.union_all(
        select(Page.id).join(tree, Page.parent_id == tree.c.id).where(*descendant_conditions)
    )


async def _lock_tree(session: AsyncSession, page: Page | None, *project_ids: uuid.UUID) -> None:
    """Serialize tree changes in the projects involved and read the page again under the lock."""
    ids = {*project_ids}
    if page is not None:
        ids.add(page.project_id)
    await session.execute(
        select(Project.id)
        .where(Project.id.in_(ids))
        .order_by(Project.id)
        .with_for_update(key_share=True)
    )
    if page is not None:
        fresh = await session.get(Page, page.id, populate_existing=True)
        if fresh is None:
            raise _not_found("Page not found")
        if fresh.project_id not in ids:
            raise _conflict("The page was moved in the meantime: try again")


async def lock_tree(session: AsyncSession, *project_ids: uuid.UUID) -> None:
    """Serialize tree changes in projects until the transaction ends.

    For a caller that locks other rows of the project's content before creating
    pages or changing whiteboards under pages: taking this lock first keeps one
    order (the project, then the rest).
    """
    await _lock_tree(session, None, *project_ids)


async def _relock(
    session: AsyncSession,
    found: PageAccess,
    minimum: Role,
    *,
    in_trash: bool | None,
    project_ids: tuple[uuid.UUID, ...] = (),
    lock_grants: bool = False,
) -> PageAccess:
    """Lock the tree, then check the caller's access again against the page as it is now.

    The check made before waiting for the lock can be out of date: another
    change may have raised, moved or trashed the page in the meantime.
    """
    await _lock_tree(session, found.page, *project_ids)
    if lock_grants:
        await permissions.lock_membership(session, found.principal, found.page.workspace_id)
    return await get_page(session, found.principal, found.page.id, minimum, in_trash=in_trash)


async def lock_for_sharing(session: AsyncSession, found: PageAccess) -> PageAccess:
    """Before giving a page to a person: wait for tree, level and reader changes, check again."""
    return await _relock(session, found, Role.VIEWER, in_trash=False, lock_grants=True)


async def lock_for_content(
    session: AsyncSession, found: PageAccess, *, allow_locked: bool = False
) -> PageAccess:
    """Before writing the content of a page: wait for tree and level changes, check again.

    Holds a share lock on the project until the transaction ends, so no level
    change, move or trash of the page runs between the check and the write.
    The write itself may run in a session of its own (the realtime room): the
    share lock does not block it. A page an editor locked is refused, unless the caller
    leaves the page as it is (``allow_locked``).
    """
    project_id = found.page.project_id
    if not await permissions.lock_active_tenancy(session, found.page.workspace_id, project_id):
        raise _not_found("Page not found")
    fresh = await get_page(session, found.principal, found.page.id, Role.EDITOR, in_trash=False)
    if fresh.page.project_id != project_id:
        raise _conflict("The page was moved in the meantime: try again")
    if not allow_locked:
        await locking.require_unlocked(session, fresh.page.id)
    return fresh


def project_attachment_level(page: Page, level_rank: int | None) -> int:
    """Project files may be attached at the page's level or higher."""
    # The files of a restricted database, or of its rows, are read by who reads it.
    if page.audience_id is not None and page.kind not in (PageKind.ROW, PageKind.DATABASE):
        raise ApiError(409, "page.private_files", "Private pages cannot upload project files")
    return max(level_rank or 0, page.level_rank)


async def _full_clearance(session: AsyncSession, found: PageAccess) -> bool:
    highest = await session.scalar(
        select(func.max(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == found.page.workspace_id
        )
    )
    return found.access.clearance_rank >= (highest or 0)


async def _editable_branch(
    session: AsyncSession, found: PageAccess, *, whole_databases: bool = False
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """The contiguous visible branch sharing the root's audience."""
    page = found.page
    eligible = (
        visible_pages(found.principal, project_id=page.project_id)
        .with_only_columns(Page.id)
        .where(Page.audience_id.is_not_distinct_from(page.audience_id))
    )
    if whole_databases:
        # Keep a nested database with its rows when it has to stay outside the branch.
        row = aliased(Page)
        # Joins that leave rows out, not lists of ids: a list as long as a large database
        # may not fit in the memory of a statement, and is then read again for every row.
        incomplete = select(row.parent_id).where(
            row.project_id == page.project_id,
            row.kind == PageKind.ROW,
            row.parent_id.is_not(None),
            ~eligible.where(Page.id == row.id).correlate(row).exists(),
        )
        if page.kind == PageKind.DATABASE and await session.scalar(
            select(incomplete.where(row.parent_id == page.id).exists())
        ):
            raise _tree_forbidden()
        eligible = eligible.where(
            ~incomplete.where(row.parent_id == Page.id).correlate(Page).exists()
        )
    ids = list(await session.scalars(select(_subtree(page.id, Page.id.in_(eligible)).c.id)))
    scope = permissions.access_scope_cte(found.principal, project_id=page.project_id)
    boards = list(
        await session.scalars(
            select(Whiteboard.id)
            .join(
                scope,
                permissions.content_visible(
                    found.principal, scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            )
            .where(matches_ids(Whiteboard.parent_page_id, ids))
        )
    )
    return ids, boards


def _tree_forbidden() -> ApiError:
    return ApiError(403, "page.tree_forbidden", "You cannot change this entire page tree")


async def _trash_branch(
    session: AsyncSession, found: PageAccess, *, purging: bool = False
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Check the boards in the affected batch and keep databases with all their rows."""
    ids, boards = await _editable_branch(session, found, whole_databases=True)
    hidden_boards = select(Whiteboard.id).where(
        matches_ids(Whiteboard.parent_page_id, ids), Whiteboard.id.not_in(boards)
    )
    if not purging:
        hidden_boards = hidden_boards.where(Whiteboard.trashed_at == found.page.trashed_at)
    if await session.scalar(select(hidden_boards.exists())):
        raise _tree_forbidden()
    return ids, boards


async def _detach_outside(
    session: AsyncSession,
    page: Page,
    ids: list[uuid.UUID],
    boards: list[uuid.UUID] | None = None,
    *,
    below: int | None = None,
) -> None:
    """Keep independent branches in their original project when their parent changes."""
    pages = update(Page).where(matches_ids(Page.parent_id, ids), ~matches_ids(Page.id, ids))
    if below is not None:
        pages = pages.where(Page.level_rank < below)
    await session.execute(pages.values(parent_id=page.parent_id))
    if boards is not None:
        whiteboards = update(Whiteboard).where(
            matches_ids(Whiteboard.parent_page_id, ids), Whiteboard.id.not_in(boards)
        )
        if below is not None:
            whiteboards = whiteboards.where(Whiteboard.level_rank < below)
        await session.execute(whiteboards.values(parent_page_id=page.parent_id))


async def _has_outside_children(
    session: AsyncSession, ids: list[uuid.UUID], boards: list[uuid.UUID]
) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(matches_ids(Page.parent_id, ids), ~matches_ids(Page.id, ids))
                | exists().where(
                    matches_ids(Whiteboard.parent_page_id, ids), Whiteboard.id.not_in(boards)
                )
            )
        )
    )


def _private_move() -> ApiError:
    return ApiError(409, "page.private_move", "Private pages stay in their project")


async def ensure_project_tree_movable(session: AsyncSession, project_id: uuid.UUID) -> None:
    """Reject a whole-project move if any private branch would stay behind."""
    if await session.scalar(
        select(exists().where(Page.project_id == project_id, Page.audience_id.is_not(None)))
    ):
        raise _private_move()


def _with_boards(payload: dict[str, Any], whiteboard_ids: list[uuid.UUID]) -> dict[str, Any]:
    """An event payload, with the whiteboards the change carried along when there are any."""
    return {**payload, "whiteboard_ids": whiteboard_ids} if whiteboard_ids else payload


def _boards_under(root_id: uuid.UUID, *conditions: Any) -> Select:
    """Ids of the whiteboards nested under a page or its descendants, trashed or not."""
    return select(Whiteboard.id).where(
        Whiteboard.parent_page_id.in_(select(_subtree(root_id).c.id)), *conditions
    )


async def _lock_boards(session: AsyncSession, root_id: uuid.UUID) -> None:
    """Lock the whiteboards under a subtree as their own changes do (``syna.whiteboards``),
    so that a write of their content checked before this change waits for it."""
    await session.execute(
        select(Whiteboard.id)
        .where(Whiteboard.id.in_(_boards_under(root_id)))
        .order_by(Whiteboard.id)
        .with_for_update()
    )


async def _get_in_project(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    project_id: uuid.UUID,
    what: str,
) -> Page:
    """A page named in a request body: one the caller can open, in the project, not trashed."""
    found = await find_page(session, principal, page_id)
    if found is None or found.page.project_id != project_id or found.page.trashed_at is not None:
        raise _not_found(f"{what} not found in this project")
    return found.page


async def _next_position(
    session: AsyncSession, project_id: uuid.UUID, parent_id: uuid.UUID | None
) -> int:
    return await next_position(session, project_id, parent_id)


async def next_position(
    session: AsyncSession, project_id: uuid.UUID, parent_id: uuid.UUID | None
) -> int:
    """The position after the last child of a page, pages and whiteboards together,
    or after the last page at the root of the project."""
    highest = select(func.max(Page.position)).where(
        Page.project_id == project_id, Page.parent_id.is_not_distinct_from(parent_id)
    )
    if parent_id is not None:
        boards = select(func.max(Whiteboard.position)).where(
            Whiteboard.project_id == project_id, Whiteboard.parent_page_id == parent_id
        )
        highest = select(func.greatest(highest.scalar_subquery(), boards.scalar_subquery()))
    position = await session.scalar(select(func.coalesce(highest.scalar_subquery(), -1) + 1))
    return position or 0


async def _place(session: AsyncSession, page: Page, before_id: uuid.UUID | None) -> None:
    await place(session, page.project_id, page.parent_id, page.id, before_id)


async def place(
    session: AsyncSession,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    child_id: uuid.UUID,
    before_id: uuid.UUID | None,
) -> None:
    """Put a child (a page or a whiteboard) before a sibling, or last, and renumber.

    Under a page, sub-pages and whiteboards share one order. At the root of the
    project only pages are ordered: whiteboards there are not in the tree.
    """
    rows = await siblings(session, project_id, parent_id)
    is_page = {id_: page for id_, _, page in rows}
    order = [id_ for id_, _, _ in rows if id_ != child_id]
    order.insert(order.index(before_id) if before_id else len(order), child_id)
    numbered = [{"id": sibling, "position": position} for position, sibling in enumerate(order)]
    page_rows = [row for row in numbered if is_page.get(row["id"], True)]
    board_rows = [row for row in numbered if not is_page.get(row["id"], True)]
    if page_rows:
        await session.execute(update(Page), page_rows)
    if board_rows:
        await session.execute(update(Whiteboard), board_rows)


async def create_page(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    *,
    title: str,
    kind: PageKind,
    icon: str | None,
    parent_id: uuid.UUID | None,
    level_rank: int | None,
    private: bool = False,
    full_width: bool | None = None,
    author_id: uuid.UUID | None = None,
    anonymous_author: bool = False,
    with_values: bool = False,
) -> Page:
    """Create a page. It takes the level of its parent, or of the project at the root.

    The rows of a database, and only they, are pages under a database page.
    """
    [page] = await create_pages(
        session,
        principal,
        access,
        entries=[(title, icon)],
        kind=kind,
        parent_id=parent_id,
        level_rank=level_rank,
        full_width=full_width,
        private=private,
        author_id=author_id,
        anonymous_author=anonymous_author,
        with_values=with_values,
    )
    return page


async def create_pages(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    *,
    entries: Sequence[tuple[str, str | None]],
    kind: PageKind,
    parent_id: uuid.UUID | None,
    level_rank: int | None,
    defer_mirror: bool = False,
    with_values: bool = False,
    private: bool = False,
    full_width: bool | None = None,
    author_id: uuid.UUID | None = None,
    anonymous_author: bool = False,
) -> list[Page]:
    """Create pages ``(title, icon)`` side by side, last under the parent, in one write.

    The checks that depend on the parent and the level are made once; each page
    emits its own ``page.create``. With ``defer_mirror`` the event says that the
    caller marks the pages for the memory mirror itself (see ``syna.pages.mirror``),
    instead of the mirror being written for each page in this transaction. ``with_values``
    says that these are rows whose values, and readers, the caller writes next.
    """
    await _lock_tree(session, None, access.project_id)
    audience_id = None
    if parent_id is None:
        if kind is PageKind.ROW:
            raise _conflict("A row is created in its database")
        floor = None
        default = await session.scalar(
            select(Project.default_level_rank).where(
                Project.id == access.project_id, permissions.active_project(Project.id)
            )
        )
        if default is None:
            raise ApiError(404, "project.not_found", "Project not found")
    else:
        parent = await _get_in_project(session, principal, parent_id, access.project_id, "Parent")
        if (kind is PageKind.ROW) != (parent.kind is PageKind.DATABASE):
            raise _conflict(
                "A row is created in its database"
                if kind is PageKind.ROW
                else "Only rows go inside a database"
            )
        audience_id = parent.audience_id
        floor = default = parent.level_rank
    if level_rank is None:
        level_rank = default
    elif floor is not None and level_rank < floor:
        raise _conflict("A page cannot be less confidential than its parent")
    else:
        await ensure_level_exists(session, access.workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    # A row starts with the readers of its database: ``syna.databases.row_access`` narrows them.
    if private or (audience_id is not None and kind is not PageKind.ROW):
        if kind not in PRIVATE_PAGE_KINDS:
            raise ApiError(
                409, "page.private_doc_only", "Only document and HTML pages can be private"
            )
        if (
            private
            and audience_id is not None
            and await audiences.list_audience_members(session, audience_id) != {access.user_id}
        ):
            raise ApiError(
                409, "page.private_parent", "Subpages inherit this private parent's audience"
            )
        if audience_id is None:
            audience = await audiences.create_audience(
                session, access.workspace_id, [access.user_id], page_owner_id=access.user_id
            )
            audience_id = audience.id
    first = await _next_position(session, access.project_id, parent_id)
    created = [
        Page(
            workspace_id=access.workspace_id,
            project_id=access.project_id,
            parent_id=parent_id,
            kind=kind,
            title=title,
            icon=icon,
            full_width=full_width,
            audience_id=audience_id,
            level_rank=level_rank,
            position=first + index,
            created_by_id=None if anonymous_author else author_id or access.user_id,
            updated_by_id=None if anonymous_author else author_id or access.user_id,
            updated_level_rank=level_rank,
            updated_by_agent=None
            if anonymous_author
            else agent_writer(session, author_id or access.user_id, level_rank),
        )
        for index, (title, icon) in enumerate(entries)
    ]
    if not anonymous_author and (agent := session.info.get(AgentRevision)):
        for page in created:
            page.created_by_agent = agent.creator(page.created_by_id, page.level_rank)
    session.add_all(created)
    await session.flush()
    for page in created:
        await events.emit(
            session,
            "page.create",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={
                "project_id": page.project_id,
                "parent_id": parent_id,
                "kind": kind,
                **({"private": True} if audience_id else {}),
                "level_rank": level_rank,
            },
            payload={
                "title": page.title,
                **({"defer_mirror": True} if defer_mirror else {}),
                **({"with_values": True} if with_values else {}),
            },
        )
    return created


# Where an image sits in the frame of a cover until someone moves it.
DEFAULT_COVER_OFFSET = 50


def _cover_unsupported() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "page.cover_unsupported",
        "Only a doc page or a database row has a cover",
    )


def _cover_kind(page: Page) -> str | None:
    if page.cover_attachment_id is not None:
        return "image"
    return "token" if page.cover_token is not None else None


def _cover_images(page_ids: Sequence[uuid.UUID] | Select) -> Select:
    """Ids of the attachments that are the image cover of some pages."""
    return select(Page.cover_attachment_id).where(
        matches_ids(Page.id, page_ids), Page.cover_attachment_id.is_not(None)
    )


async def _follow_covers(session: AsyncSession, page_ids: Sequence[uuid.UUID]) -> None:
    """Bring the image covers of pages whose project or level just changed in step: an image
    is in the project of its page and exactly as confidential as it."""
    if not page_ids:
        return
    rows = (
        await session.execute(
            select(Page.cover_attachment_id, Page.project_id, Page.level_rank).where(
                matches_ids(Page.id, page_ids), Page.cover_attachment_id.is_not(None)
            )
        )
    ).all()
    for attachment_id, project_id, level_rank in rows:
        await storage.align_attachments(
            session, [attachment_id], project_id=project_id, level_rank=level_rank
        )
        await storage.set_attachment_level(session, [attachment_id], level_rank=level_rank)


@dataclass
class _Carried:
    """What goes along with pages to another project, each at its level there: the files
    they show and the memory items with them. ``staying`` names the files that stay."""

    files: dict[uuid.UUID, int]
    items: dict[uuid.UUID, int]
    staying: list[StayingFile]


async def _named_for(
    session: AsyncSession, principal: Principal, files: list[StayingFile]
) -> list[StayingFile]:
    """The files that stay, each named only when the mover can open it now: their ids are
    in the pages the mover reads, their names are not. A file in the trash, or whose memory
    item is, is never named: who may still see it there is not checked here."""
    if not files:
        return files
    scope = permissions.access_scope_cte(principal)
    readable = set(
        await session.scalars(
            select(Attachment.id)
            .join(
                scope,
                permissions.content_visible(
                    principal,
                    scope,
                    Attachment.project_id,
                    Attachment.level_rank,
                    audience_id=Attachment.audience_id,
                ),
            )
            .where(
                Attachment.id.in_([file.id for file in files]),
                Attachment.trashed_at.is_(None),
                ~exists().where(
                    MemoryFile.attachment_id == Attachment.id,
                    MemoryItem.id == MemoryFile.item_id,
                    MemoryItem.trashed_at.is_not(None),
                ),
            )
        )
    )
    return [
        file.model_copy(update={"name": file.name if file.id in readable else None})
        for file in files
    ]


def _files_in(
    values: Mapping[str, Any] | None, properties: Sequence[Mapping[str, Any]] | None
) -> set[uuid.UUID]:
    """The attachments in the Files cells of a database row."""
    from syna.databases.compute import _uuids

    found = set()
    for prop in properties or ():
        if prop.get("type") == "files":
            found.update(_uuids((values or {}).get(prop.get("id"))))
    return found


async def _carried_files(
    session: AsyncSession,
    page: Page,
    page_levels: Mapping[uuid.UUID, int],
    target_id: uuid.UUID,
    *,
    board_levels: Mapping[uuid.UUID, int] | None = None,
    only: Collection[uuid.UUID] | None = None,
    only_items: Collection[uuid.UUID] | None = None,
) -> _Carried:
    """The files of the project that pages leaving it show, and what goes along with them.

    ``page_levels`` are the pages that leave, at their level in the target, and
    ``board_levels`` the whiteboards that go with them: the facts resting only on their
    mirrors go too. A page shows the
    files of its blocks, of the Files cells of a row and the ones imported into it. A file
    stays when anything else holds it in the project: a page that stays (or one of another
    project) shows or cites it in its stored content, a row that stays has it in a cell, an
    import gave it to a page that stays, or its memory item stays
    (``memory.plan_sources_move``). The usage is read from the stored content in one
    statement, not from the references derived from it later. ``only`` and ``only_items``
    limit what may go: an undo takes back only what the move brought. The rows are locked
    until the move ends: the pages, then items before files as their own changes do.
    Nothing is changed.
    """
    from syna.databases.models import Database, DatabaseRow
    from syna.imports.models import ImportAsset

    page_ids = list(page_levels)
    shown: dict[uuid.UUID, set[uuid.UUID]] = {}
    # The pages first, in a stable order, as the refresh of their mirrors does before it
    # locks the facts derived from them: one waits for the other instead of a deadlock.
    for page_id, content, values, properties in await session.execute(
        select(Page.id, Page.content_json, DatabaseRow.values, Database.properties)
        .outerjoin(DatabaseRow, DatabaseRow.id == Page.id)
        .outerjoin(Database, Database.id == Page.parent_id)
        .where(matches_ids(Page.id, page_ids))
        .order_by(Page.id)
        .with_for_update(of=Page)
    ):
        for attachment_id in document.attachment_ids(content) | _files_in(values, properties):
            shown.setdefault(attachment_id, set()).add(page_id)
    for page_id, attachment_id in await session.execute(
        select(ImportAsset.page_id, ImportAsset.attachment_id).where(
            matches_ids(ImportAsset.page_id, page_ids)
        )
    ):
        shown.setdefault(attachment_id, set()).add(page_id)
    if only is not None:
        shown = {
            attachment_id: pages for attachment_id, pages in shown.items() if attachment_id in only
        }
    # A page without files still takes the facts resting only on pages that move.
    rows = []
    if shown:
        candidates = (
            select(Attachment.id)
            .where(
                Attachment.id.in_(shown),
                Attachment.project_id == page.project_id,
                Attachment.purpose.in_(LISTED_PURPOSES),
            )
            .scalar_subquery()
        )
        await session.execute(
            select(MemoryItem.id)
            .join(MemoryFile, MemoryFile.item_id == MemoryItem.id)
            .where(MemoryFile.attachment_id.in_(candidates))
            .order_by(MemoryItem.id)
            .with_for_update(of=MemoryItem)
        )
        rows = (
            await session.execute(
                select(
                    Attachment.id,
                    Attachment.file_name,
                    Attachment.level_rank,
                    Attachment.trashed_at,
                    MemoryItem.id.label("item_id"),
                    MemoryItem.audience_id,
                    memory.tied_to_project().label("tied"),
                    ImportAsset.page_id.label("owner_id"),
                )
                .outerjoin(MemoryFile, MemoryFile.attachment_id == Attachment.id)
                .outerjoin(MemoryItem, MemoryItem.id == MemoryFile.item_id)
                .outerjoin(ImportAsset, ImportAsset.attachment_id == Attachment.id)
                .where(Attachment.id.in_(candidates))
                .order_by(Attachment.id)
                .with_for_update(of=Attachment)
            )
        ).all()
    item_of = {row.item_id: row.id for row in rows if row.item_id is not None}
    used = {row.id for row in rows if row.owner_id is not None and row.owner_id not in page_levels}
    if rows:
        # Pages and rows of the workspace that mention a file or its item, as stored now.
        mentions = [str(row.id) for row in rows] + [str(item_id) for item_id in item_of]
        staying_page = aliased(Page)
        for content, values, properties in await session.execute(
            select(staying_page.content_json, DatabaseRow.values, Database.properties)
            .outerjoin(DatabaseRow, DatabaseRow.id == staying_page.id)
            .outerjoin(Database, Database.id == staying_page.parent_id)
            .where(
                staying_page.workspace_id == page.workspace_id,
                staying_page.id.not_in(page_ids),
                or_(
                    *(cast(staying_page.content_json, Text).contains(id_) for id_ in mentions),
                    *(cast(DatabaseRow.values, Text).contains(id_) for id_ in mentions),
                ),
            )
        ):
            cited, _ = document.references(content)
            used |= document.attachment_ids(content) | _files_in(values, properties)
            used |= {item_of[item_id] for item_id in cited if item_id in item_of}
    # A file of no memory item in the trash shows only to editors (its memory item decides
    # for the others): it stays when more of them would see it in the trash of the target.
    gains = (
        await memory.editors_gain(session, page.workspace_id, page.project_id, target_id)
        if any(row.item_id is None and row.trashed_at is not None for row in rows)
        else set()
    )
    moving = {}
    # The files held back only because moving them would show them to more people.
    widening = set()
    for row in rows:
        level = max(row.level_rank, *(page_levels[page_id] for page_id in shown[row.id]))
        hidden = row.item_id is None and row.trashed_at is not None
        if row.id in used or row.tied:
            continue
        if hidden and any(lo < level <= hi for lo, hi in gains):
            widening.add(row.id)
            continue
        moving[row.id] = level
    # The items of the files that stay too: a fact resting on one of them and on a page that
    # goes would lose its evidence.
    file_levels = {row.id: row.level_rank for row in rows}
    mirrored = {**page_levels, **(board_levels or {})}
    plan = await memory.plan_sources_move(
        session,
        page.workspace_id,
        page.project_id,
        target_id,
        {
            item_id: moving.get(file_id, file_levels[file_id])
            for item_id, file_id in item_of.items()
        },
        {
            mirror_id: mirrored[uuid.UUID(external_id)]
            for mirror_id, external_id in await session.execute(
                select(MemoryItem.id, MemoryItem.external_id).where(
                    MemoryItem.kind == MemoryKind.PAGE,
                    MemoryItem.project_id == page.project_id,
                    matches_ids(MemoryItem.external_id, [str(id_) for id_ in mirrored]),
                )
            )
        },
        allowed=only_items,
        kept={item_id for item_id, file_id in item_of.items() if file_id not in moving},
    )
    # An undo too: taking the pages back takes the fact apart from its evidence the same way.
    if plan.split:
        raise ApiError(
            409,
            "page.move_splits_fact",
            "A fact rests on these pages and on a file that stays in the project: moving the "
            "pages would take its evidence apart",
            params={"fact_count": len(plan.split)},
        )
    for item_id in plan.staying:
        if moving.pop(item_of[item_id], None) is not None and item_id in plan.widening:
            widening.add(item_of[item_id])
    return _Carried(
        moving,
        plan.levels,
        [
            StayingFile(
                id=row.id,
                name=row.file_name if row.audience_id is None else None,
                reason="widening" if row.id in widening else "used",
            )
            for row in rows
            if row.id not in moving
        ],
    )


async def _carry_files(
    session: AsyncSession,
    carried: _Carried,
    page_ids: Collection[uuid.UUID],
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    writer: Provenance,
) -> list[uuid.UUID]:
    """Move what :func:`_carried_files` found to the project of the pages: the files at
    least at the level given (no level goes down) and the memory items. An imported file
    that stays leaves the page it was imported into: it is a file of its project from then
    on, and no longer follows that page. Returns the ids of the files and items moved."""
    from syna.imports.models import ImportAsset

    for floor in set(carried.files.values()):
        await storage.align_attachments(
            session,
            [attachment_id for attachment_id, rank in carried.files.items() if rank == floor],
            project_id=target_id,
            level_rank=floor,
        )
    left = list(
        await session.scalars(
            delete(ImportAsset)
            .where(
                ImportAsset.attachment_id.in_([file.id for file in carried.staying]),
                matches_ids(ImportAsset.page_id, page_ids),
            )
            .returning(ImportAsset.attachment_id)
        )
    )
    if left:
        await session.execute(
            update(Attachment)
            .where(Attachment.id.in_(left))
            .values(purpose=AttachmentPurpose.PAGE)
            .execution_options(synchronize_session=False)
        )
    moved = await memory.move_planned(session, source_id, target_id, carried.items, writer=writer)
    return [*carried.files, *moved]


async def _lock_cover(session: AsyncSession, page: Page) -> None:
    """Lock the page row and read it again, so a cover changed meanwhile is the one seen."""
    await session.get(Page, page.id, with_for_update=True, populate_existing=True)


async def _drop_cover_image(session: AsyncSession, page: Page) -> None:
    """Let go of the image of the cover: the page owns its attachment, which goes with it."""
    if page.cover_attachment_id is not None:
        await storage.purge_attachments(session, [page.cover_attachment_id])
        page.cover_attachment_id = None


async def _change_cover(
    session: AsyncSession, page: Page, change: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Set a built-in cover, move the image of the cover, or remove the cover (``change`` None).

    Returns what to record when the cover changed, nothing else.
    """
    before = (_cover_kind(page), page.cover_token, page.cover_offset)
    if change is not None and "offset" in change:
        if page.cover_attachment_id is None:
            raise _conflict("Only the image of a cover can be moved")
        page.cover_offset = change["offset"]
    else:
        if page.kind not in COVER_KINDS:
            if change is None:
                return None
            raise _cover_unsupported()
        await _drop_cover_image(session, page)
        page.cover_token = change["token"] if change is not None else None
        page.cover_offset = DEFAULT_COVER_OFFSET
    after = (_cover_kind(page), page.cover_token, page.cover_offset)
    if after == before:
        return None
    return {"from": before[0], "to": after[0], **({"token": after[1]} if after[1] else {})}


async def set_cover_image(
    session: AsyncSession,
    found: PageAccess,
    upload: storage.Readable,
    *,
    file_name: str | None,
    content_type: str | None,
    agent: "AgentRevision | None" = None,
) -> Page:
    """Make an uploaded image the cover of a doc page or a row, in its project and at its level.

    The image is stored through the attachments of the project, with the type check of
    the images a page shows; the previous image of the cover goes away. ``agent`` marks
    the change as made by an agent, as :func:`update_page` does.
    """
    found = await lock_for_content(session, found)
    page = found.page
    await _lock_cover(session, page)
    if page.kind not in COVER_KINDS:
        raise _cover_unsupported()
    level_rank = project_attachment_level(page, None)
    kind = storage.safe_content_type(content_type)
    if kind not in INLINE_TYPES:
        raise ApiError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "page.cover_not_image",
            "The cover is a PNG, JPEG, GIF or WebP image",
        )
    attachment = await storage.create_attachment(
        session,
        found.access,
        upload,
        file_name=file_name,
        content_type=kind,
        level_rank=level_rank,
        purpose=AttachmentPurpose.COVER,
        audience_id=page.audience_id,
    )
    before = _cover_kind(page)
    await _drop_cover_image(session, page)
    page.cover_attachment_id = attachment.id
    page.cover_token = None
    page.cover_offset = DEFAULT_COVER_OFFSET
    page.updated_at = datetime.now(UTC)
    page.updated_by_id = found.access.user_id
    page.updated_level_rank = page.level_rank
    page.updated_by_agent = agent_writer(session, found.access.user_id, page.level_rank, agent)
    await session.flush()
    await _record_cover(session, page, {"from": before, "to": "image"})
    return page


async def _record_cover(session: AsyncSession, page: Page, metadata: dict[str, Any]) -> None:
    await events.emit(
        session,
        "page.change_cover",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata=metadata,
    )


async def lock_row_version(session: AsyncSession, row_id: uuid.UUID) -> None:
    """Take the row's values lock without moving its version on: before its page's lock, as
    writing its values does."""
    # Plain SQL: the row's model lives in a package that imports this one.
    await session.execute(
        text("INSERT INTO database_rows (id) VALUES (:id) ON CONFLICT DO NOTHING"), {"id": row_id}
    )
    await session.execute(
        text("SELECT 1 FROM database_rows WHERE id = :id FOR NO KEY UPDATE"), {"id": row_id}
    )


async def _advance_row_version(session: AsyncSession, row_id: uuid.UUID) -> None:
    """Take the row's values lock and move its version on: a write made against the version
    read before a rename is refused. The row is locked before its page, as writing its
    values does."""
    await session.execute(
        text("INSERT INTO database_rows (id) VALUES (:id) ON CONFLICT DO NOTHING"), {"id": row_id}
    )
    await session.execute(
        text("UPDATE database_rows SET version = version + 1 WHERE id = :id"), {"id": row_id}
    )


async def update_page(
    session: AsyncSession,
    found: PageAccess,
    changes: dict[str, Any],
    *,
    advance_row_version: bool = True,
    agent: "AgentRevision | None" = None,
) -> None:
    """Rename, change the icon, the width, the sections under the text or the cover.

    ``changes`` holds only the fields to change; a ``cover`` that is None removes it (see
    :func:`_change_cover`). Renaming a row moves its version on, unless the caller does
    (``advance_row_version``): a write made from before the rename is then refused."""
    found = await lock_for_content(session, found)
    page = found.page
    if "cover" in changes:
        await _lock_cover(session, page)
    if changes.get("page_layout") is not None and page.kind is not PageKind.ROW:
        raise ApiError(
            422, "page.layout_of_rows", "Only the page of a database row has properties to place"
        )
    title = changes.get("title")
    renamed = title is not None and title != page.title
    if renamed:
        if advance_row_version and page.kind is PageKind.ROW:
            await _advance_row_version(session, page.id)
        page.title = title
    if "icon" in changes:
        page.icon = changes["icon"]
    display_changes = {}
    for field in display.FIELDS:
        if field in changes and (previous := getattr(page, field)) != changes[field]:
            setattr(page, field, changes[field])
            display_changes[field] = {"from": previous, "to": changes[field]}
    cover = await _change_cover(session, page, changes["cover"]) if "cover" in changes else None
    if not session.is_modified(page):
        return
    page.updated_at = datetime.now(UTC)
    page.updated_by_id = found.access.user_id
    page.updated_level_rank = page.level_rank
    page.updated_by_agent = agent_writer(session, found.access.user_id, page.level_rank, agent)
    await session.flush()
    if display_changes:
        await events.emit(
            session,
            "page.change_display",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={"changes": display_changes},
        )
    if cover is not None:
        await _record_cover(
            session,
            page,
            {
                "from": cover["from"],
                "to": cover["to"],
                **({"token": cover["token"]} if "token" in cover else {}),
            },
        )
    if renamed:
        await verification.reset_after_edit(session, page.id, (found.access.user_id,))
        await _record_rename(session, page.workspace_id, page.id, title)


async def _record_rename(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    page_id: uuid.UUID,
    title: str,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    await events.emit(
        session,
        "page.rename",
        workspace_id=workspace_id,
        target_type="page",
        target_id=page_id,
        actor_user_id=actor_user_id,
        payload={"title": title},
    )


async def _is_inside(session: AsyncSession, root_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    subtree = _subtree(root_id)
    return bool(await session.scalar(select(exists().where(subtree.c.id == page_id))))


async def _fits_inside(session: AsyncSession, narrower: uuid.UUID | None, wider: uuid.UUID) -> bool:
    """Whether pages of one audience came from another product, which has them one inside the
    other, and everybody in it is in the wider one too."""
    from syna.pages.privacy import brought_in

    if narrower is None or not await session.scalar(
        select(Audience.id).where(Audience.id == narrower, brought_in())
    ):
        return False
    members = await audiences.list_audience_members(session, narrower)
    return bool(members) and members <= await audiences.list_audience_members(session, wider)


async def _raise_descendants(session: AsyncSession, page: Page) -> list[uuid.UUID]:
    """Raise the descendants that are below the level of the page; returns their ids."""
    raised = await session.scalars(
        update(Page)
        .where(Page.id.in_(select(_subtree(page.id).c.id)), Page.level_rank < page.level_rank)
        .values(level_rank=page.level_rank)
        .returning(Page.id)
        .execution_options(synchronize_session=False)
    )
    return list(raised)


async def _raise_whiteboards(session: AsyncSession, page: Page) -> list[uuid.UUID]:
    """Raise the whiteboards under the subtree that are below the level of the page."""
    raised = await session.scalars(
        update(Whiteboard)
        .where(
            Whiteboard.id.in_(_boards_under(page.id)),
            Whiteboard.level_rank < page.level_rank,
        )
        .values(level_rank=page.level_rank)
        .returning(Whiteboard.id)
        .execution_options(synchronize_session=False)
    )
    return list(raised)


async def sibling_before(
    session: AsyncSession,
    principal: Principal,
    before_id: uuid.UUID,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None,
) -> uuid.UUID:
    """A child of ``parent_id`` (a page, or a whiteboard under a page) to place something before.

    Anything the caller cannot open, or that is not under that parent, is refused
    the same way.
    """
    found = await find_page(session, principal, before_id)
    if found is not None:
        sibling = found.page
        if sibling.project_id != project_id or sibling.trashed_at is not None:
            raise _not_found("The page to place this one before not found in this project")
        if sibling.parent_id != parent_id:
            raise _conflict("The page to place this one before is not under the new parent")
        return sibling.id
    if parent_id is not None:
        scope = permissions.access_scope_cte(principal, project_id=project_id)
        board = await session.scalar(
            select(Whiteboard.id)
            .join(
                scope,
                permissions.content_visible(
                    principal, scope, Whiteboard.project_id, Whiteboard.level_rank
                ),
            )
            .where(
                Whiteboard.id == before_id,
                Whiteboard.project_id == project_id,
                Whiteboard.parent_page_id == parent_id,
                Whiteboard.trashed_at.is_(None),
            )
        )
        if board is not None:
            return board
    raise _not_found("The page to place this one before not found in this project")


def _too_large_to_move(page: Page, *, merging: bool) -> ApiError:
    limit = MAX_PAGES_TO_ANOTHER_PROJECT
    stays = "A database with more rows than that stays in its project"
    if merging:
        return ApiError(
            409,
            "project.merge_too_large",
            f"“{page.title or 'Untitled'}” holds more than {limit} pages and rows, the most that "
            "change project together. Move some of the pages in it to the top level of the "
            f"project, then merge again. {stays}",
            params={"limit": limit, "title": page.title or ""},
        )
    return ApiError(
        409,
        "page.move_too_large",
        f"At most {limit} pages change project together, the rows of the databases included. "
        f"Move the pages in it on their own, a few at a time. {stays}",
        params={"limit": limit},
    )


async def move_page(
    session: AsyncSession,
    principal: Principal,
    found: PageAccess,
    *,
    project_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
    before_id: uuid.UUID | None,
    dry_run: bool = False,
    confirm_widening: bool = False,
    confirm_site_offline: bool | None = None,
    history: MoveHistory | None = None,
    whole_tree: bool = False,
) -> tuple[list[uuid.UUID], ContentMoveChange | None, str | None]:
    """Move a page with its subtree, or reorder it among its siblings.

    Under a more confidential parent the page and the descendants below that
    level are raised to it. Returns the ids of the pages whose audience changed
    (the ones raised, or the whole subtree when it went to another project) and,
    for another project, who gains access. ``dry_run`` checks the move and
    returns who would gain access without changing anything; a move that widens
    who reads the subtree needs ``confirm_widening`` and a person at a browser
    (``ensure_widening_confirmed``), so neither tokens nor background work make one.
    """
    receipt = history.receipt if history else None
    if receipt is not None:
        project_id, parent_id, before_id = (
            receipt.origin.project_id,
            receipt.origin.parent_id,
            receipt.origin.before_id,
        )
        confirm_widening = False
    target_project = project_id or found.page.project_id
    found = await _relock(
        session,
        found,
        Role.EDITOR,
        in_trash=None if whole_tree else False,
        project_ids=(target_project,),
        lock_grants=history is not None,
    )
    page = found.page
    if page.kind is PageKind.ROW:
        raise _conflict("A row stays in its database: change its position there")
    origin = {"project_id": page.project_id, "parent_id": page.parent_id}
    changing_location = target_project != page.project_id or parent_id != page.parent_id
    if changing_location:
        await _lock_boards(session, page.id)
    if target_project != page.project_id:
        target = await permissions.require_project_access(
            session, principal, target_project, Role.EDITOR
        )
        if target.workspace_id != page.workspace_id:
            raise _conflict("A page cannot be moved to another workspace")

    parent = None
    if parent_id is not None:
        parent = await _get_in_project(session, principal, parent_id, target_project, "Parent")
        # One that came from another product for fewer people than its parent keeps its place
        # in it, and may go inside another page that all of them read.
        if (
            parent.audience_id is not None
            and parent.audience_id != page.audience_id
            and not await _fits_inside(session, page.audience_id, parent.audience_id)
        ):
            raise ApiError(
                409,
                "page.private_parent",
                "Only pages with the same audience can move under this private page",
            )
        if parent.kind is PageKind.DATABASE:
            raise _conflict("Only rows go inside a database")
        if changing_location and await _is_inside(session, page.id, parent.id):
            raise _conflict("A page cannot be moved inside itself")
    if history is not None:
        before_id = await history.check(
            session,
            page,
            Location(project_id=target_project, parent_id=parent_id, before_id=before_id),
        )
    if before_id is not None and receipt is None:
        if before_id == page.id:
            raise _conflict("The page to place this one before is not under the new parent")
        before_id = await sibling_before(session, principal, before_id, target_project, parent_id)

    change = None
    carried = _Carried({}, {}, [])
    if target_project != page.project_id:
        if page.audience_id is not None:
            raise _private_move()
        inside = _subtree(page.id).c.id
        if await session.scalar(
            select(
                exists().where(
                    Page.id.in_(select(inside)),
                    Page.kind == PageKind.ROW,
                    Page.audience_id.is_not(None),
                )
            )
        ):
            raise ApiError(
                409,
                "page.restricted_rows_move",
                "A database that limits who reads its rows stays in its project",
            )
        # A whole-tree move requires authority at every possible level, even on an
        # empty page. Independently private branches always stay in the old project.
        if not await _full_clearance(session, found):
            raise ApiError(
                403, "page.move_clearance", "Moving a project tree requires full clearance"
            )
        moving, moving_boards = await _editable_branch(session, found)
        # What was allowed to go can always come back.
        if receipt is None and len(moving) > MAX_PAGES_TO_ANOTHER_PROJECT:
            raise _too_large_to_move(page, merging=whole_tree)
        if (whole_tree or receipt is not None) and await _has_outside_children(
            session, moving, moving_boards
        ):
            raise _tree_forbidden() if whole_tree else move_history_changed()
        floor = parent.level_rank if parent is not None else 0
        levels = []
        # The pages and whiteboards that go, at their level in the target.
        placed: dict[uuid.UUID, int] = {}
        page_levels = {}
        board_levels = {}
        for model, ids in [(Page, moving), (Whiteboard, moving_boards)]:
            for id_, rank in await session.execute(
                select(model.id, model.level_rank).where(matches_ids(model.id, ids))
            ):
                levels.append(rank)
                placed[id_] = max(rank, floor)
                (page_levels if model is Page else board_levels)[id_] = max(rank, floor)
        # A project merge brings all the files of the project along on its own.
        if not whole_tree:
            carried = await _carried_files(
                session,
                page,
                page_levels,
                target_project,
                board_levels=board_levels,
                only=history.undo_files if history is not None else None,
                only_items=history.undo_items if history is not None else None,
            )
            if history is not None:
                await history.confirm_files(session)
        going = {**placed, **carried.files, **carried.items}
        # Everything that goes has its inputs readable where it goes, judging the inputs
        # that go too (the mirrors of the pages with them) where they will be.
        arriving = {
            **going,
            **{
                mirror_id: placed[uuid.UUID(external_id)]
                for mirror_id, external_id in await session.execute(
                    select(MemoryItem.id, MemoryItem.external_id).where(
                        MemoryItem.kind == MemoryKind.PAGE,
                        MemoryItem.project_id == page.project_id,
                        matches_ids(MemoryItem.external_id, [str(id_) for id_ in placed]),
                    )
                )
            },
        }
        for id_ in await dependencies.with_inputs(session, going):
            await dependencies.check_place(
                session,
                principal,
                id_,
                page.workspace_id,
                target_project,
                going[id_],
                arriving=arriving,
            )
        change = await move_change(
            session,
            page.workspace_id,
            page.project_id,
            target_project,
            {max(rank, floor) for rank in levels}
            | set(carried.files.values())
            | set(carried.items.values()),
            len(levels),
        )
        change.files_staying = await _named_for(session, principal, carried.staying)
    # The published site of the project loses its start page when that page leaves the project,
    # alone or with a page above it, or takes another place in it (its publication then needs
    # confirming again).
    site_offline = None
    if changing_location:
        site_offline = await session.scalar(
            select(PublicSite.slug).where(
                PublicSite.project_id == page.project_id,
                PublicSite.published_at.is_not(None),
                matches_ids(PublicSite.root_id, moving)
                if change is not None
                else PublicSite.root_id == page.id,
            )
        )
        shared = await _shared_by_moving(session, page, parent, target_project)
        if change is None:
            change = shared
        elif shared is not None:
            change.gained_total += shared.gained_total
            change.gained_access += shared.gained_access
            change.widening = True
        if change is not None:
            change.site_offline = site_offline
    if dry_run:
        return [], change, site_offline
    ensure_widening_confirmed(
        principal, change, confirm_widening, "page.widening_confirmation_required"
    )
    # Whoever saw a preview without it learns before the site goes offline.
    if confirm_site_offline is False and site_offline:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "page.site_offline_confirmation_required",
            "Moving it takes the published site of the project offline: preview the move, "
            "then confirm it",
            params={
                "move_change": change.model_dump(mode="json") if change else None,
                "site_offline": site_offline,
            },
        )

    if history is not None:
        await history.carry(session, list(carried.files), list(carried.items))
    affected: list[uuid.UUID] = []
    boards_moved: list[uuid.UUID] = []
    if target_project != page.project_id:
        # The whiteboards under the subtree follow through their foreign key.
        boards_moved = moving_boards
        if not whole_tree:
            await _detach_outside(session, page, moving, moving_boards)
        # Detached first: at every statement a child is in the project of its parent.
        page.parent_id = None
        await session.flush()
        affected = list(
            await session.scalars(
                update(Page)
                .where(Page.id.in_(select(_subtree(page.id).c.id)))
                .values(project_id=target_project)
                .returning(Page.id)
                .execution_options(synchronize_session=False)
            )
        )
        await session.refresh(page)
    if (
        changing_location
        and target_project == origin["project_id"]
        and parent
        and parent.level_rank > page.level_rank
    ):
        ids, boards = await _editable_branch(session, found)
        await _detach_outside(session, page, ids, boards, below=parent.level_rank)
    page.parent_id = parent_id
    await session.flush()
    if page.trashed_at is not None or (whole_tree and before_id is None):
        page.position = await _next_position(session, target_project, parent_id)
    else:
        await _place(session, page, before_id)

    old_level = page.level_rank
    raised: list[uuid.UUID] = []
    boards_raised: list[uuid.UUID] = []
    if changing_location and parent is not None and parent.level_rank > old_level:
        page.level_rank = parent.level_rank
        await session.flush()
        raised = [page.id, *await _raise_descendants(session, page)]
        boards_raised = await _raise_whiteboards(session, page)

    if affected:
        from syna.automations.service import rebind_moved_databases

        await rebind_moved_databases(
            session, page.workspace_id, origin["project_id"], target_project, affected
        )
    await _follow_covers(session, affected or raised)
    sources = await _carry_files(
        session,
        carried,
        affected,
        origin["project_id"],
        target_project,
        memory_writer(session, principal.user_id, principal.token_id),
    )
    # What went to another project with its inputs, checked readable where it went at its
    # level there: neither the move nor the raise under the parent withdraws it.
    retained = [*sources, *affected, *boards_moved] if affected else []
    if changing_location:
        await events.emit(
            session,
            "page.move",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={
                "from": origin,
                "to": {"project_id": target_project, "parent_id": parent_id},
                **(
                    {"gained_access": change.gained_total, "pages": change.items}
                    if change is not None
                    else {}
                ),
                # What went along, so that the event is listed only to who can read all of it.
                **({"page_ids": affected, "whiteboard_ids": boards_moved} if affected else {}),
            },
            # Content derived from the files and items that went along is withdrawn too,
            # except what went along with its inputs (checked readable where it went):
            # them, the pages and the whiteboards.
            payload=_with_boards(
                {
                    **({"source_ids": sources} if sources else {}),
                    **({"retained_ids": retained} if retained else {}),
                },
                boards_moved,
            ),
        )
    else:
        await events.emit(
            session,
            "page.reorder",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
        )
    if raised:
        await events.emit(
            session,
            "page.change_level",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={"from": old_level, "to": page.level_rank, "reason": "move"},
            payload=_with_boards(
                {"page_ids": raised, **({"retained_ids": retained} if retained else {})},
                boards_raised,
            ),
        )
    if history is not None:
        await history.finish(session, page)
    return affected or raised, change, site_offline


# --- Confidentiality level --------------------------------------------------


async def _audience(
    session: AsyncSession, page: Page, low: int, high: int
) -> list[PageAudienceMember]:
    """Members who reach the project of the page with a clearance in ``[low, high)``."""
    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    member_ids = select(AudienceMember.user_id).where(
        AudienceMember.audience_id == page.audience_id
    )
    rows = await session.execute(
        select(User.id, User.name)
        .join(overview, overview.c.user_id == User.id)
        .where(
            overview.c.project_id == page.project_id,
            overview.c.clearance_rank >= low,
            *([User.id.in_(member_ids)] if page.audience_id else []),
            overview.c.clearance_rank < high,
        )
        .order_by(User.name, User.id)
    )
    members = [PageAudienceMember(user_id=row.id, name=row.name) for row in rows]
    return members + [
        PageAudienceMember(user_id=given.user_id, name=given.name)
        for given in await _given(session, page.id)
        if low <= given.ceiling < high
    ]


async def change_level(
    session: AsyncSession,
    principal: Principal,
    found: PageAccess,
    level_rank: int,
    *,
    confirm_lowering: bool,
    dry_run: bool,
) -> tuple[PageLevelChange, list[uuid.UUID]]:
    """Change the level of a page; returns the outcome and the ids of the pages changed.

    Raising also raises the descendants that would fall below the page.
    Lowering is refused below the parent, widens the audience and must be
    confirmed: ``dry_run`` returns who would gain access without changing anything.
    """
    found = await _relock(session, found, Role.EDITOR, in_trash=False)
    page = found.page
    await _lock_boards(session, page.id)
    old = page.level_rank
    await ensure_level_exists(session, page.workspace_id, level_rank)
    permissions.ensure_can_assign_level(found.access, level_rank)
    lowering = level_rank < old
    if lowering:
        await dependencies.check_place(
            session, principal, page.id, page.workspace_id, page.project_id, level_rank
        )
    if lowering and page.parent_id is not None:
        floor = await session.scalar(select(Page.level_rank).where(Page.id == page.parent_id))
        if floor is not None and level_rank < floor:
            raise _conflict("A page cannot be less confidential than its parent")

    audience = await _audience(session, page, min(old, level_rank), max(old, level_rank))
    ids, boards = await _editable_branch(session, found)
    below = await session.scalar(
        select(func.count())
        .select_from(Page)
        .where(
            matches_ids(Page.id, ids),
            Page.id != page.id,
            Page.level_rank < level_rank,
        )
    )
    below = (below or 0) + (
        await session.scalar(
            select(func.count())
            .select_from(Whiteboard)
            .where(Whiteboard.id.in_(boards), Whiteboard.level_rank < level_rank)
        )
        or 0
    )
    changed: list[uuid.UUID] = []
    applied = not dry_run and level_rank != old
    if applied:
        if lowering and not confirm_lowering:
            raise _conflict(
                "Lowering the level lets more people open the page: confirm it explicitly"
            )
        if lowering:
            permissions.ensure_browser_session(principal)
        if level_rank > old:
            await _detach_outside(session, page, ids, boards, below=level_rank)
        page.level_rank = level_rank
        await session.flush()
        changed = [page.id, *await _raise_descendants(session, page)]
        boards_raised = await _raise_whiteboards(session, page)
        await _follow_covers(session, changed)
        await events.emit(
            session,
            "page.change_level",
            workspace_id=page.workspace_id,
            target_type="page",
            target_id=page.id,
            metadata={
                "from": old,
                "to": level_rank,
                "gained_access": len(audience) if lowering else 0,
                "lost_access": 0 if lowering else len(audience),
                "raised_descendants": len(changed) - 1,
                # The sub-pages and boards raised, so that the event is listed only to who
                # can read every one of them.
                "page_ids": changed[1:],
                "whiteboard_ids": boards_raised,
            },
            payload=_with_boards(
                {"page_ids": changed, "access_user_ids": [member.user_id for member in audience]},
                boards_raised,
            ),
        )
    known = await people.seen(session, principal, page.workspace_id)
    told = [member for member in audience if known is None or member.user_id in known]
    outcome = PageLevelChange(
        applied=applied,
        from_rank=old,
        to_rank=level_rank,
        gained_access=told if lowering else [],
        lost_access=[] if lowering else told,
        hidden_people=len(audience) - len(told),
        raised_descendants=below or 0,
        has_public_link=(
            await public_link_lookup(session, page.id) if public_link_lookup is not None else False
        ),
        page=await page_out(session, principal, page.id),
    )
    return outcome, changed


# --- Trash ------------------------------------------------------------------


async def trash_page(
    session: AsyncSession, found: PageAccess, *, protect_branch: bool = False
) -> list[uuid.UUID]:
    """Move a page and its subtree to the trash; returns the ids of the pages trashed."""
    found = await _relock(session, found, Role.EDITOR, in_trash=False)
    page = found.page
    await _lock_boards(session, page.id)
    ids, board_ids = await _trash_branch(session, found)
    if protect_branch and await _has_outside_children(session, ids, board_ids):
        raise history_changed()
    await _detach_outside(session, page, ids)
    now = datetime.now(UTC)
    trashed = list(
        await session.scalars(
            update(Page)
            .where(matches_ids(Page.id, ids), Page.trashed_at.is_(None))
            .values(trashed_at=now)
            .returning(Page.id)
            .execution_options(synchronize_session=False)
        )
    )
    # So do the images of their covers.
    await session.execute(
        update(Attachment)
        .where(Attachment.id.in_(_cover_images(trashed)), Attachment.trashed_at.is_(None))
        .values(trashed_at=now)
        .execution_options(synchronize_session=False)
    )
    # The whiteboards under the subtree go with it, as one batch with the pages.
    boards = list(
        await session.scalars(
            update(Whiteboard)
            .where(Whiteboard.id.in_(board_ids), Whiteboard.trashed_at.is_(None))
            .values(trashed_at=now)
            .returning(Whiteboard.id)
            .execution_options(synchronize_session=False)
        )
    )
    await events.emit(
        session,
        "page.trash",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        payload=_with_boards({"page_ids": trashed}, boards),
    )
    return trashed


async def has_descendants(session: AsyncSession, page_id: uuid.UUID) -> bool:
    """For mutation guards under the tree lock, including inaccessible and trashed children."""
    return bool(
        await session.scalar(
            select(
                or_(
                    exists().where(Page.parent_id == page_id),
                    exists().where(Whiteboard.parent_page_id == page_id),
                )
            )
        )
    )


async def restore_page(
    session: AsyncSession, found: PageAccess, *, protect_branch: bool = False
) -> list[uuid.UUID]:
    """Take a page out of the trash with the subtree that was trashed with it.

    A page whose parent is still in the trash comes back at the root of its project.
    """
    found = await _relock(session, found, Role.EDITOR, in_trash=True)
    page = found.page
    await _lock_boards(session, page.id)
    batch = page.trashed_at
    ids, board_ids = await _trash_branch(session, found)
    if protect_branch and await _has_outside_children(session, ids, board_ids):
        raise history_changed()
    await _detach_outside(session, page, ids)
    if page.parent_id is not None:
        parent_trashed = await session.scalar(
            select(Page.trashed_at).where(Page.id == page.parent_id)
        )
        if parent_trashed is not None:
            if page.kind is PageKind.ROW:
                raise _conflict("Restore the database of this row first")
            page.parent_id = None
            page.position = await _next_position(session, page.project_id, None)
            await session.flush()
    restored = list(
        await session.scalars(
            update(Page)
            .where(matches_ids(Page.id, ids), Page.trashed_at == batch)
            .values(trashed_at=None)
            .returning(Page.id)
            .execution_options(synchronize_session=False)
        )
    )
    await session.execute(
        update(Attachment)
        .where(Attachment.id.in_(_cover_images(restored)), Attachment.trashed_at == batch)
        .values(trashed_at=None)
        .execution_options(synchronize_session=False)
    )
    # The whiteboards trashed with the subtree come back with it; the others stay.
    boards = list(
        await session.scalars(
            update(Whiteboard)
            .where(Whiteboard.id.in_(board_ids), Whiteboard.trashed_at == batch)
            .values(trashed_at=None)
            .returning(Whiteboard.id)
            .execution_options(synchronize_session=False)
        )
    )
    await events.emit(
        session,
        "page.restore",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        payload=_with_boards({"page_ids": restored}, boards),
    )
    return restored


def _trash_root():
    parent = aliased(Page)
    return and_(
        Page.trashed_at.is_not(None),
        ~exists().where(parent.id == Page.parent_id, parent.trashed_at == Page.trashed_at),
    )


async def list_trash(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[TrashedPage]:
    """Trashed pages the caller can open: one entry per subtree trashed together."""
    rows = await session.execute(
        visible_pages(principal, project_id=project_id)
        .where(_trash_root())
        .order_by(Page.trashed_at.desc(), Page.id)
    )
    return [
        TrashedPage(
            id=page.id,
            project_id=page.project_id,
            kind=page.kind,
            title=page.title,
            icon=page.icon,
            level_rank=page.level_rank,
            trashed_at=page.trashed_at,
            purge_at=page.trashed_at + TRASH_RETENTION,
        )
        for page in (row.Page for row in rows)
    ]


async def _record_purge(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    page_id: uuid.UUID,
    reason: str,
    page_ids: list[uuid.UUID],
    whiteboard_ids: list[uuid.UUID],
) -> None:
    """``whiteboard_ids``: the whiteboards the purge detached (the foreign key keeps
    them), for the whiteboards domain to delete with their images and mirrors."""
    await events.emit(
        session,
        "page.purge",
        workspace_id=workspace_id,
        target_type="page",
        target_id=page_id,
        metadata={"reason": reason},
        payload=_with_boards({"page_ids": page_ids}, whiteboard_ids),
    )


async def purge_page(
    session: AsyncSession, found: PageAccess, *, trashed_only: bool = False
) -> list[uuid.UUID]:
    """Delete a trashed page and its subtree for good; returns the ids of the pages deleted."""
    found = await _relock(session, found, Role.ADMIN, in_trash=True)
    page = found.page
    await hold.ensure_not_held(session, page.workspace_id)
    await _lock_boards(session, page.id)
    if not await session.scalar(select(Page.id).where(Page.id == page.id, _trash_root())):
        raise _conflict("Only a trash entry can be purged independently")
    purged, boards = await _trash_branch(session, found, purging=True)
    if trashed_only and await session.scalar(
        select(
            or_(
                exists().where(matches_ids(Page.id, purged), Page.trashed_at.is_(None)),
                exists().where(Whiteboard.id.in_(boards), Whiteboard.trashed_at.is_(None)),
            )
        )
    ):
        raise _conflict("Only a subtree already in the trash can be purged")
    await _detach_outside(session, page, purged)
    covers = list(await session.scalars(_cover_images(purged)))
    await session.execute(delete(Page).where(Page.id == page.id))
    await storage.purge_attachments(session, covers)
    await _record_purge(session, page.workspace_id, page.id, "manual", purged, boards)
    return purged


async def purge_expired_trash(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete for good the pages trashed more than `TRASH_RETENTION` ago.

    Run daily by the task ``pages.purge_trash``; the caller commits. Returns the
    number of pages deleted.
    """
    cutoff = (now or datetime.now(UTC)) - TRASH_RETENTION
    trashed = (
        Page.trashed_at < cutoff,
        permissions.active_project(Page.project_id),
        hold.not_held(Page.workspace_id),
    )
    expired = select(Page.id).where(*trashed).cte("expired", recursive=True)
    expired = expired.union_all(select(Page.id).join(expired, Page.parent_id == expired.c.id))
    boards = list(
        await session.scalars(
            select(Whiteboard.id).where(Whiteboard.parent_page_id.in_(select(expired.c.id)))
        )
    )
    covers = list(await session.scalars(_cover_images(select(expired.c.id))))
    rows = (
        await session.execute(delete(Page).where(*trashed).returning(Page.id, Page.workspace_id))
    ).all()
    await storage.purge_attachments(session, covers)
    for index, row in enumerate(rows):
        # The whiteboards detached by this purge, wherever they were in the subtrees.
        detached = boards if index == 0 else []
        await _record_purge(session, row.workspace_id, row.id, "expired", [row.id], detached)
    return len(rows)


# --- Stored content and revisions -------------------------------------------


@dataclass(frozen=True)
class AgentRevision:
    agent: PageRevisionAgent | None
    label: str | None
    title: str | None = None
    renamed_by_id: uuid.UUID | None = None
    expected_title: str | None = None
    authorize_rename_retry: Callable[[AsyncSession], Awaitable[bool]] | None = None
    retry: bool = False
    # Who the agent is: its token (none for the assistant) and the client it named.
    token_id: uuid.UUID | None = None
    client_name: str | None = None
    # Written through the API with an access token rather than through MCP.
    through_api: bool = False
    # Written by the person from another server they linked: no agent, but its token is kept.
    linked: bool = False
    # An agent of the workspace (``syna.agents``), which writes with no person asking.
    agent_id: uuid.UUID | None = None

    @classmethod
    def for_token(cls, principal: Principal) -> "AgentRevision | None":
        if principal.token_id is None:
            return None
        return cls(
            None if principal.is_linked else PageRevisionAgent.MCP,
            None,
            token_id=principal.token_id,
            client_name=principal.token_name,
            through_api=True,
            linked=principal.is_linked,
        )

    def writer(self, user_id: uuid.UUID | None, level_rank: int) -> dict[str, Any] | None:
        """What ``Page.updated_by_agent`` keeps of the change the agent makes."""
        if self.agent is None and not self.linked:
            return None
        return {
            "agent": ChangeWriter.LINK.value if self.linked else self.agent.value,
            "token_id": str(self.token_id) if self.token_id else None,
            "client_name": self.client_name,
            "user_id": str(user_id) if user_id else None,
            "level_rank": level_rank,
            **({"agent_id": str(self.agent_id)} if self.agent_id else {}),
        }

    def creator(self, user_id: uuid.UUID | None, level_rank: int) -> dict[str, Any] | None:
        """What ``Page.created_by_agent`` keeps of the agent that creates the page."""
        return self.writer(user_id, level_rank) if user_id is not None else None


def memory_writer(
    session: AsyncSession, user_id: uuid.UUID | None, token_id: uuid.UUID | None
) -> Provenance:
    agent = session.info.get(AgentRevision)
    if user_id is not None and agent and agent.agent is not None:
        return Provenance(user_id, agent.token_id, agent.client_name, is_agent=True)
    if agent and agent.linked:
        return Provenance(user_id)
    return Provenance(user_id, token_id)


def agent_writer(
    session: AsyncSession,
    user_id: uuid.UUID | None,
    level_rank: int,
    agent: AgentRevision | None = None,
) -> dict[str, Any] | None:
    # Nested writes (including CSV rows and templates) share the tool's session.
    # A realtime room writes in its own session and supplies the agent explicitly.
    if user_id is None:
        return None
    agent = agent or session.info.get(AgentRevision)
    return agent.writer(user_id, level_rank) if agent else None


async def content_writer(
    session: AsyncSession, editor_id: uuid.UUID | None, level_rank: int, agent: AgentRevision | None
) -> dict[str, Any]:
    values: dict[str, Any] = {"updated_by_id": editor_id}
    if await has_change_writers(session):
        values.update(
            updated_level_rank=level_rank if editor_id is not None else None,
            updated_by_agent=agent_writer(session, editor_id, level_rank, agent),
        )
    return values


async def _add_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    page_id: uuid.UUID,
    kind: PageRevisionKind,
    title: str,
    state: bytes,
    page_version: int,
    level_rank: int,
    user_id: uuid.UUID | None,
    content_author_id: uuid.UUID | None,
    label: str | None = None,
    agent: PageRevisionAgent | None = None,
    agent_token_id: uuid.UUID | None = None,
    agent_client: str | None = None,
    restored_from_id: uuid.UUID | None = None,
    via_cli: bool = False,
) -> PageRevision:
    revision = PageRevision(
        page_id=page_id,
        kind=kind,
        label=label,
        agent=agent,
        agent_token_id=agent_token_id if agent else None,
        agent_client=agent_client if agent else None,
        title=title,
        state=state,
        page_version=page_version,
        level_rank=level_rank,
        created_by_id=user_id,
        content_author_id=content_author_id,
        restored_from_id=restored_from_id,
        origin=None,
        # Not the transaction time: two revisions kept by one change stay in order.
        created_at=datetime.now(UTC),
    )
    session.add(revision)
    await session.flush()
    metadata = {"page_id": page_id, "kind": kind, "restored_from_id": restored_from_id}
    if via_cli:
        metadata["via"] = "cli"
    await events.emit(
        session,
        "page_revision.create",
        workspace_id=workspace_id,
        target_type="page_revision",
        target_id=revision.id,
        metadata=metadata,
        actor_user_id=user_id,
        # Automatic revisions are routine: only the ones a person asked for are audited.
        audit=kind is not PageRevisionKind.AUTO,
    )
    return revision


async def _record_contributors(
    session: AsyncSession, page_id: uuid.UUID, user_ids: Collection[uuid.UUID], level_rank: int
) -> None:
    """Note that ``user_ids`` wrote in the page, at its level now (``PageContributor``)."""
    table = PageContributor.__table__
    insert = pg_insert(PageContributor).values(
        [
            {"page_id": page_id, "user_id": user_id, "level_rank": level_rank}
            for user_id in sorted(user_ids)
        ]
    )
    await session.execute(
        insert.on_conflict_do_update(
            index_elements=[table.c.page_id, table.c.user_id],
            set_={"level_rank": func.least(table.c.level_rank, insert.excluded.level_rank)},
        )
    )


async def store_content(
    session: AsyncSession,
    page_id: uuid.UUID,
    *,
    state: bytes,
    text: str,
    snapshot: dict[str, Any] | None,
    editor_id: uuid.UUID | None,
    content_author_known: bool = True,
    restored_from_id: uuid.UUID | None = None,
    restore_via_cli: bool = False,
    agent_revision: AgentRevision | None = None,
    editor_ids: Collection[uuid.UUID] | None = None,
    has_inserted_answer: bool = False,
    keep_first: bool = False,
) -> int | None:
    """Store the document of a page with what was derived from it; returns the new version.

    The state being replaced is kept as an automatic revision when the last
    revision is older than `AUTO_REVISION_INTERVAL`, and always before a
    restore, so that no restore loses work. A restore or an agent write also
    keeps the new version in this transaction. With ``keep_first``, the first save
    also keeps a checkpoint. An agent renaming a row moves the row version on, as
    :func:`update_page` does. Returns None when the page is gone.
    """
    renames_row = (
        agent_revision is not None
        and agent_revision.title is not None
        and await session.scalar(select(Page.kind).where(Page.id == page_id)) is PageKind.ROW
    )
    if renames_row:
        # The row before its page, as writing its values locks them.
        await lock_row_version(session, page_id)
    page = (
        await session.execute(
            select(
                Page.workspace_id,
                Page.title,
                Page.state,
                Page.version,
                Page.level_rank,
                Page.content_text,
                Page.content_json,
                Page.created_at,
                Page.updated_by_id,
                Page.content_author_id,
            )
            .where(Page.id == page_id)
            # Not a key update, as the room's own lock: revisions inserted elsewhere go on.
            .with_for_update(key_share=True)
        )
    ).one_or_none()
    if page is None:
        return None
    last = (
        await session.execute(
            select(PageRevision.page_version, PageRevision.created_at)
            .where(PageRevision.page_id == page_id)
            .order_by(PageRevision.created_at.desc(), PageRevision.id)
            .limit(1)
        )
    ).one_or_none()
    now = datetime.now(UTC)
    kept = last is not None and last.page_version == page.version
    due = now - (last.created_at if last else page.created_at) >= AUTO_REVISION_INTERVAL
    if page.state is not None and not kept and (due or restored_from_id is not None):
        await _add_revision(
            session,
            workspace_id=page.workspace_id,
            page_id=page_id,
            kind=PageRevisionKind.AUTO,
            title=page.title,
            state=page.state,
            page_version=page.version,
            level_rank=page.level_rank,
            user_id=page.updated_by_id,
            content_author_id=page.content_author_id,
        )

    version = page.version + 1
    content_author_id = editor_id if content_author_known else None
    title = page.title
    renamed_by_id = None
    if (
        agent_revision is not None
        and agent_revision.title is not None
        and agent_revision.expected_title == page.title
        and (
            not agent_revision.retry
            or (
                agent_revision.authorize_rename_retry is not None
                and await agent_revision.authorize_rename_retry(session)
            )
        )
    ):
        title = agent_revision.title
        renamed_by_id = agent_revision.renamed_by_id
    await session.execute(
        update(Page)
        .where(Page.id == page_id)
        .values(
            title=title,
            state=state,
            content_text=text,
            content_json=snapshot,
            version=version,
            updated_at=now,
            **await content_writer(session, editor_id, page.level_rank, agent_revision),
            content_author_id=content_author_id,
            has_inserted_answer=Page.has_inserted_answer | has_inserted_answer,
        )
        .execution_options(synchronize_session=False)
    )
    if snapshot is not None:
        from syna.databases import views as database_views

        await database_views.sync_page_views(session, page_id, snapshot, previous=page.content_json)
    if editor_ids is None:
        editor_ids = (editor_id,) if editor_id is not None else ()
    if (editor_ids or restore_via_cli) and state != page.state:
        await verification.reset_after_edit(session, page_id, editor_ids)
    if editor_ids and (state != page.state or title != page.title):
        await _record_contributors(session, page_id, editor_ids, page.level_rank)
    first_save = keep_first and page.version == 0
    if restored_from_id is not None or agent_revision is not None or first_save:
        kind = PageRevisionKind.AUTO
        if restored_from_id is not None:
            kind = PageRevisionKind.RESTORE
        elif agent_revision is not None:
            kind = PageRevisionKind.MANUAL
        await _add_revision(
            session,
            workspace_id=page.workspace_id,
            page_id=page_id,
            kind=kind,
            title=title,
            state=state,
            page_version=version,
            level_rank=page.level_rank,
            user_id=renamed_by_id or editor_id,
            content_author_id=content_author_id,
            label=agent_revision.label if agent_revision else None,
            agent=agent_revision.agent if agent_revision else None,
            agent_token_id=agent_revision.token_id if agent_revision else None,
            agent_client=agent_revision.client_name if agent_revision else None,
            restored_from_id=restored_from_id,
            via_cli=restore_via_cli,
        )
    if title != page.title:
        if renames_row:
            await _advance_row_version(session, page_id)
        await _record_rename(
            session, page.workspace_id, page_id, title, actor_user_id=renamed_by_id
        )
    await events.emit(
        session,
        "page.change_content",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page_id,
        actor_user_id=editor_id,
        payload={"text": text, "text_changed": text != page.content_text, "version": version},
        # A signal between domains, emitted every few seconds while a page is edited.
        audit=False,
    )
    return version


async def copy_content(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    editor_id: uuid.UUID | None,
    databases: Mapping[str, str] | None = None,
    views: Mapping[str, str] | None = None,
) -> None:
    """Make the document of one page the document of another (see :func:`document.for_copy`).

    The page is stored as it is now: flush the realtime room of the source first. No
    revision of the source is copied. The views that belong to the database blocks of the
    source are copied for the blocks of the copy.
    """
    found = (
        await session.execute(
            select(Page, Page.state).where(Page.id == source_id).with_for_update(read=True)
        )
    ).one_or_none()
    if found is not None:
        await dependencies.inherit(session, found[0], target_id)
    source = (
        await session.execute(
            select(
                Page.state,
                Page.has_inserted_answer,
                Page.kind,
                Page.content_text,
                Page.content_json,
            ).where(Page.id == source_id)
        )
    ).one_or_none()
    if source is None:
        return
    if not source.state:
        if source.has_inserted_answer:
            await session.execute(
                update(Page).where(Page.id == target_id).values(has_inserted_answer=True)
            )
        return
    state, text, snapshot = source.state, source.content_text, None
    if source.kind is not PageKind.HTML:
        from syna.databases import views as database_views

        owned = await database_views.copy_page_views(
            session,
            source_id,
            target_id,
            source.content_json,
            databases=databases or {},
            user_id=editor_id,
        )
        doc = document.for_copy(source.state, databases=databases, views={**(views or {}), **owned})
        text, snapshot = document.derive(doc)
        state = doc.get_update()
    await store_content(
        session,
        target_id,
        state=state,
        text=text,
        snapshot=snapshot,
        editor_id=editor_id,
        has_inserted_answer=source.has_inserted_answer,
    )


async def save_version(
    session: AsyncSession,
    found: PageAccess,
    label: str | None,
    *,
    agent: AgentRevision | None = None,
) -> PageRevision:
    """Keep the stored content of a page as a revision, on request."""
    found = await lock_for_content(session, found, allow_locked=True)
    page = found.page
    state, version, content_author_id = (
        await session.execute(
            select(Page.state, Page.version, Page.content_author_id).where(Page.id == page.id)
        )
    ).one()
    return await _add_revision(
        session,
        workspace_id=page.workspace_id,
        page_id=page.id,
        kind=PageRevisionKind.MANUAL,
        title=page.title,
        state=state or b"",
        page_version=version,
        level_rank=page.level_rank,
        user_id=found.access.user_id,
        content_author_id=content_author_id,
        label=label,
        agent=agent.agent if agent else None,
        agent_token_id=agent.token_id if agent else None,
        agent_client=agent.client_name if agent else None,
    )


async def mark_agent_change(
    session: AsyncSession,
    page_id: uuid.UUID,
    version: int,
    agent: AgentRevision,
    user_id: uuid.UUID | None,
) -> None:
    """Record that the agent made the stored ``version`` of the page, written in this
    transaction without saying who wrote it (from a template, or a confirmed edit)."""
    level_rank = await session.scalar(
        select(Page.level_rank).where(Page.id == page_id, Page.version == version)
    )
    if level_rank is None:
        return
    await session.execute(
        update(Page)
        .where(Page.id == page_id)
        .values(updated_by_agent=agent.writer(user_id, level_rank), updated_level_rank=level_rank)
        .execution_options(synchronize_session=False)
    )


def _revision_visible(
    principal: Principal, scope: CTE, level_rank: ColumnElement[int]
) -> ColumnElement[bool]:
    return and_(
        permissions.content_visible(
            principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
        ),
        permissions.content_visible(principal, scope, Page.project_id, level_rank),
    )


async def keep_writing_version(
    session: AsyncSession,
    page_id: uuid.UUID,
    version: int,
    user_id: uuid.UUID,
    *,
    agent: PageRevisionAgent | None,
) -> None:
    """Keep the result of a confirmed writing edit in the transaction that stores it."""
    page = (
        await session.execute(
            select(Page.workspace_id, Page.title, Page.state, Page.level_rank).where(
                Page.id == page_id, Page.version == version
            )
        )
    ).one()
    await _add_revision(
        session,
        workspace_id=page.workspace_id,
        page_id=page_id,
        kind=PageRevisionKind.MANUAL,
        title=page.title,
        state=page.state,
        page_version=version,
        level_rank=page.level_rank,
        user_id=user_id,
        content_author_id=user_id,
        agent=agent,
    )
    if agent is not None:
        await mark_agent_change(session, page_id, version, AgentRevision(agent, None), user_id)


async def _revisions(session: AsyncSession, principal: Principal, page_id: uuid.UUID) -> Select:
    """The revisions the caller may read, with the names of the saver and content author.

    A revision is read at the level it was kept at, on top of the access to
    the page: one kept while the page was more confidential stays out of
    reach, without a trace, for who cannot read that level.
    """
    known = await people.limits(session, principal)
    scope = permissions.access_scope_cte(principal)
    earlier = aliased(PageRevision)
    author = aliased(User)
    restored_from_shown = exists().where(
        earlier.id == PageRevision.restored_from_id,
        earlier.page_id == PageRevision.page_id,
        _revision_visible(principal, scope, earlier.level_rank),
    )
    return (
        select(
            PageRevision,
            people.named(known, Page.workspace_id).label("name"),
            restored_from_shown.label("restored_from_shown"),
            people.named(known, Page.workspace_id, author).label("author_name"),
        )
        .join(Page, Page.id == PageRevision.page_id)
        .join(scope, _revision_visible(principal, scope, PageRevision.level_rank))
        .outerjoin(User, User.id == PageRevision.created_by_id)
        .outerjoin(author, author.id == PageRevision.content_author_id)
        .where(PageRevision.page_id == page_id)
        .options(undefer_group("agent"), undefer(PageRevision.origin))
    )


def revision_out(
    revision: PageRevision, created_by_name: str | None, restored_from_shown: bool = False
) -> PageRevisionOut:
    return PageRevisionOut(
        id=revision.id,
        kind=revision.kind,
        label=revision.label,
        agent=revision.agent,
        agent_token_id=revision.agent_token_id,
        agent_client=revision.agent_client,
        title=revision.title,
        created_at=revision.created_at,
        created_by_id=revision.created_by_id,
        created_by_name=created_by_name,
        origin=revision.origin if revision.created_by_id is None else None,
        restored_from_id=revision.restored_from_id if restored_from_shown else None,
    )


async def list_revisions(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> list[PageRevisionOut]:
    """Revisions of a page the caller may read, newest first."""
    rows = await session.execute(
        (await _revisions(session, principal, page_id)).order_by(
            PageRevision.created_at.desc(), PageRevision.id
        )
    )
    return [revision_out(revision, name, shown) for revision, name, shown, _ in rows]


async def get_revision(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, revision_id: uuid.UUID
) -> tuple[PageRevision, str | None, bool]:
    """A revision the caller may read, with its state loaded, the name of who kept it
    and whether the revision it restored may be named; 404 otherwise."""
    row = await _get_revision(
        session,
        (await _revisions(session, principal, page_id)).where(PageRevision.id == revision_id),
    )
    return row.PageRevision, row.name, row.restored_from_shown


async def latest_revision(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> PageRevision:
    """Load the latest revision through the page and revision access scope."""
    latest = aliased(PageRevision)
    latest_id = (
        select(latest.id)
        .where(latest.page_id == page_id)
        .order_by(latest.created_at.desc(), latest.id)
        .limit(1)
        .scalar_subquery()
    )
    row = await _get_revision(
        session, (await _revisions(session, principal, page_id)).where(PageRevision.id == latest_id)
    )
    return row.PageRevision


def require_restorable_level(found: PageAccess, revision: PageRevision) -> None:
    if revision.level_rank > found.page.level_rank:
        raise ApiError(
            409,
            "page.revision_level",
            "Raise the page's confidentiality to restore this version.",
        )


async def get_restore_revision(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, version: int
) -> tuple[PageRevision, str | None, bool]:
    row = await _get_revision(
        session,
        (await _revisions(session, principal, page_id)).where(
            PageRevision.kind == PageRevisionKind.RESTORE, PageRevision.page_version == version
        ),
    )
    return row.PageRevision, row.name, row.restored_from_shown


async def _get_revision(session: AsyncSession, stmt: Select) -> Row:
    row = (await session.execute(stmt.options(undefer(PageRevision.state)))).one_or_none()
    if row is None:
        raise _not_found("Revision not found")
    return row


async def current_revision_state(session: AsyncSession, found: PageAccess) -> Row:
    known = await people.limits(session, found.principal)
    scope = permissions.access_scope_cte(found.principal, project_id=found.page.project_id)
    row = (
        await session.execute(
            select(
                Page.state,
                Page.version,
                Page.updated_at,
                people.named(known, Page.workspace_id).label("name"),
                Page.level_rank,
                Page.title,
            )
            .join_from(
                Page,
                scope,
                permissions.content_visible(
                    found.principal,
                    scope,
                    Page.project_id,
                    Page.level_rank,
                    audience_id=Page.audience_id,
                ),
            )
            .outerjoin(User, User.id == Page.content_author_id)
            .where(Page.id == found.page.id)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "page.not_found", "Page not found.")
    return row


async def revision_checkpoints(
    session: AsyncSession,
    found: PageAccess,
    after_version: int,
    through_version: int,
    *,
    limit: int,
) -> list[tuple[int, bytes, RevisionChangeAuthor]]:
    """Read up to one checkpoint per version, with provenance when it is recorded."""
    rows = await session.execute(
        (await _revisions(session, found.principal, found.page.id))
        .where(
            PageRevision.page_version > after_version, PageRevision.page_version <= through_version
        )
        .options(undefer(PageRevision.state))
        .ext(distinct_on(PageRevision.page_version))
        .order_by(
            PageRevision.page_version,
            PageRevision.agent.is_not(None).desc(),
            (PageRevision.kind == PageRevisionKind.RESTORE).desc(),
            (PageRevision.kind == PageRevisionKind.AUTO).desc(),
            PageRevision.created_at,
            PageRevision.id,
        )
        .limit(limit)
    )
    checkpoints = []
    for revision, _, _, author_name in rows:
        agent = (
            revision.agent
            if author_name and revision.content_author_id == revision.created_by_id
            else None
        )
        checkpoints.append(
            (
                revision.page_version,
                revision.state,
                RevisionChangeAuthor(
                    name=author_name or (revision.origin or {}).get("author"),
                    agent=agent,
                    at=revision.created_at,
                ),
            )
        )
    return checkpoints


# --- The audit log ----------------------------------------------------------

# What an event targets when it is about content: a database and its rows are pages.
_AUDITED_CONTENT = (
    "page",
    "page_revision",
    "database",
    "database_row",
    "whiteboard",
    "attachment",
    "memory_item",
)
# The metadata keys under which an event names content by its id (a page, database, row,
# whiteboard, attachment or memory item, or what a comment is on), alone or in a list, at
# any depth. Every key an audited event stores is either one of these or one that names
# no content: ``tests/test_audit_content.py`` walks every audit call to keep it so.
_AUDITED_REFERENCES = (
    "attachment_id",
    "attachment_ids",
    "database_id",
    "from_parent_page_id",
    "input_ids",
    "item_id",
    "item_ids",
    "page_id",
    "page_ids",
    "parent_id",
    "parent_page_id",
    "restored_from_id",
    "row_id",
    "row_ids",
    "source_id",
    "source_row_id",
    "target_id",
    "whiteboard_ids",
    "withdrawn_attachment_ids",
    "withdrawn_page_ids",
)


def _metadata_values(path: str, name: str) -> tuple[Any, ColumnElement[str]]:
    """The values at ``path`` in the metadata of an event, as a table and as text."""
    values = (
        func.jsonb_path_query(AuditEvent.details, literal_column(f"'{path}'::jsonpath"))
        .table_valued("value", name=name)
        .render_derived()
    )
    return values, values.c.value.op("#>>", return_type=Text)(literal_column("'{}'"))


async def _audited_content(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, include_deleted: bool
) -> ColumnElement[bool]:
    """An event is listed only to who can read now the content it is about or refers to.

    That is its target when it is a page, revision, database, row, whiteboard, attachment
    or memory item, every reference of :data:`_AUDITED_REFERENCES`, and any such content
    of the workspace whose id is somewhere in its metadata. A memory item is read as the
    memory reads it (project, level, audience, and a fact under review only by editors).
    Content that no longer exists is known only to a reader of every level of every
    project, and a memory item only if the log shows it had no audience: to anyone else
    an event about it says nothing.
    """
    scope = permissions.access_scope(principal, workspace_id=workspace_id).cte()
    readable = union_all(
        select(cast(Page.id, Text).label("id")).join(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        ),
        select(cast(PageRevision.id, Text))
        .join(Page, Page.id == PageRevision.page_id)
        .join(scope, _revision_visible(principal, scope, PageRevision.level_rank)),
        select(cast(Whiteboard.id, Text)).join(
            scope,
            permissions.content_visible(
                principal, scope, Whiteboard.project_id, Whiteboard.level_rank
            ),
        ),
        select(cast(Attachment.id, Text)).join(
            scope,
            permissions.content_visible(
                principal,
                scope,
                Attachment.project_id,
                Attachment.level_rank,
                audience_id=Attachment.audience_id,
            ),
        ),
        select(cast(MemoryItem.id, Text)).join(
            scope,
            and_(
                memory_access.reachable(principal, scope),
                or_(
                    MemoryItem.kind != MemoryKind.FACT,
                    MemoryItem.review_status == ReviewStatus.APPROVED,
                    scope.c.role.in_(memory_access.EDITOR_ROLES),
                ),
            ),
        ),
    ).cte()
    hidden = union_all(
        *(
            select(cast(table.id, Text).label("id")).where(
                table.workspace_id == workspace_id,
                cast(table.id, Text).not_in(select(readable.c.id)),
            )
            for table in (Page, Whiteboard, Attachment, MemoryItem)
        ),
        select(cast(PageRevision.id, Text))
        .join(Page, Page.id == PageRevision.page_id)
        .where(
            Page.workspace_id == workspace_id,
            cast(PageRevision.id, Text).not_in(select(readable.c.id)),
        ),
    ).cte()
    reads_everything = False
    if include_deleted and principal.project_ids is None:
        clearance = await session.scalar(
            select(
                func.max(
                    permissions.workspace_scope(principal, workspace_id=workspace_id)
                    .subquery()
                    .c.clearance_rank
                )
            )
        )
        highest = await session.scalar(
            select(func.max(ConfidentialityLevel.rank)).where(
                ConfidentialityLevel.workspace_id == workspace_id
            )
        )
        reads_everything = clearance is not None and (highest is None or clearance >= highest)

    # No clearance reaches an audience: a memory item that no longer exists is known to
    # who reads everything only when every event about it that says its audience says
    # it had none. An item the log never placed (an unaudited import) is not.
    logged = aliased(AuditEvent)
    open_memory = (
        select(logged.target_id)
        .where(
            logged.workspace_id == workspace_id,
            logged.target_type == "memory_item",
            logged.details.has_key("audience_id"),
        )
        .group_by(logged.target_id)
        .having(func.bool_and(logged.details["audience_id"].astext.is_(None)))
    )

    # Keep past private page ids hidden after their rows have been purged.
    private_history = (
        select(logged.target_id)
        .where(
            logged.workspace_id == workspace_id,
            logged.target_type == "page",
            logged.details["private"].as_boolean(),
        )
        .union_all(
            select(func.jsonb_array_elements_text(logged.details["page_ids"])).where(
                logged.workspace_id == workspace_id,
                logged.action == "page.change_privacy",
                logged.details["private"].as_boolean(),
            )
        )
    )

    def unknown(value: ColumnElement[str], *, memory: bool = False) -> ColumnElement[bool]:
        if not reads_everything:
            return value.not_in(select(readable.c.id))
        if memory:
            return or_(
                value.in_(select(hidden.c.id)),
                and_(value.not_in(select(readable.c.id)), value.not_in(open_memory)),
            )
        return or_(
            value.in_(select(hidden.c.id)),
            and_(value.in_(private_history), value.not_in(select(readable.c.id))),
        )

    is_memory = AuditEvent.target_type == "memory_item"
    conditions = [
        or_(
            AuditEvent.target_type.is_(None),
            AuditEvent.target_type.not_in(_AUDITED_CONTENT),
            and_(~is_memory, ~unknown(AuditEvent.target_id)),
            and_(is_memory, ~unknown(AuditEvent.target_id, memory=True)),
        )
    ]
    for index, key in enumerate(_AUDITED_REFERENCES):
        values, value = _metadata_values(f"lax $.**.{key}[*]", f"audit_reference_{index}")
        memory = key in {"input_ids", "item_id", "item_ids"}
        conditions.append(
            ~exists(select(1).select_from(values).where(unknown(value, memory=memory)))
        )
    # What a comment is on, when that is a memory item.
    values, value = _metadata_values(
        'lax $.** ? (@.target_type == "memory_item").target_id', "audit_memory_reference"
    )
    conditions.append(~exists(select(1).select_from(values).where(unknown(value, memory=True))))
    values, value = _metadata_values("strict $.**", "audit_value")
    conditions.append(~exists(select(1).select_from(values).where(value.in_(select(hidden.c.id)))))
    return and_(*conditions)


audit.restrict_to_readers(None, _audited_content)
