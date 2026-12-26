"""Whiteboards: levels, trash, stored content, the memory mirror and the preview.

Functions add and flush; the caller commits. Who may read or change a
whiteboard is decided by ``syna.permissions``: every query that returns
whiteboards joins the access scope of the caller through
:func:`visible_whiteboards`.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from pycrdt import Doc
from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer, with_expression

from syna import events, jobs, permissions
from syna.auth.models import User
from syna.db import after_outer_commit
from syna.errors import ApiError
from syna.memory import service as memory
from syna.memory.content import UNKNOWN_WRITER, Provenance
from syna.memory.models import WHITEBOARD_SOURCE_TYPE
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.models import Page, PageKind, ReferenceTarget
from syna.pages.move_history import Location, MoveHistory
from syna.pages.schemas import PageBreadcrumb
from syna.pages.service import TRASH_RETENTION
from syna.permissions import Principal, ProjectAccess
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards import document, preview
from syna.whiteboards.models import (
    MirrorState,
    Whiteboard,
    WhiteboardImage,
    WhiteboardReference,
)
from syna.whiteboards.schemas import (
    WhiteboardAudienceMember,
    WhiteboardLevelChange,
    WhiteboardOut,
    WhiteboardTrashed,
    WhiteboardUpdate,
)
from syna.workspaces import hold
from syna.workspaces.models import Project, Role
from syna.workspaces.schemas import ContentMoveChange
from syna.workspaces.service import (
    ensure_level_exists,
    ensure_widening_confirmed,
    lock_workspace_of,
    move_change,
)

# How long after a change of the text the memory mirror is refreshed: edits keep arriving
# while people draw, and the mirror follows once they pause.
MIRROR_DELAY = timedelta(seconds=30)
# A mirror still pending after this long is enqueued again by the sweeper.
MIRROR_STALE_AFTER = timedelta(minutes=10)
MIRROR_SOURCE_TYPE = WHITEBOARD_SOURCE_TYPE

# A whiteboard that shows more targets keeps the first ones: the scene is written by clients.
MAX_REFERENCES = 1000

# The limit for client previews and the target for worker previews.
PREVIEW_MAX_BYTES = 512 * 1024
PREVIEW_TYPES = {"image/png", "image/svg+xml"}
PREVIEW_DELAY = timedelta(seconds=5)


@dataclass(frozen=True, slots=True)
class WhiteboardAccess:
    """A whiteboard the caller can open, with the caller's role and clearance in its project."""

    whiteboard: Whiteboard
    access: ProjectAccess
    principal: Principal


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail)


# --- Reading ----------------------------------------------------------------


def visible_whiteboards(principal: Principal, *, project_id: uuid.UUID | None = None) -> Select:
    """``SELECT Whiteboard, role, clearance_rank`` for the whiteboards the caller can open.

    Trashed whiteboards are included: filter on ``Whiteboard.trashed_at``.
    """
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    parent_id = pages.readable_parent(principal, scope, Whiteboard.parent_page_id)
    return (
        select(Whiteboard, scope.c.role, scope.c.clearance_rank)
        .options(with_expression(Whiteboard.readable_parent_id, parent_id))
        .join(
            scope,
            permissions.content_visible(
                principal, scope, Whiteboard.project_id, Whiteboard.level_rank
            ),
        )
    )


async def find_whiteboard(
    session: AsyncSession, principal: Principal, whiteboard_id: uuid.UUID
) -> WhiteboardAccess | None:
    row = (
        await session.execute(
            visible_whiteboards(principal)
            .options(undefer(Whiteboard.icon))
            .where(Whiteboard.id == whiteboard_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        return None
    board: Whiteboard = row.Whiteboard
    access = ProjectAccess(
        principal.user_id, board.workspace_id, board.project_id, row.role, row.clearance_rank
    )
    return WhiteboardAccess(board, access, principal)


async def get_whiteboard(
    session: AsyncSession,
    principal: Principal,
    whiteboard_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
    *,
    in_trash: bool | None = None,
) -> WhiteboardAccess:
    """The whiteboard, or 404 when the caller cannot open it (its existence is not revealed).

    ``in_trash`` requires the whiteboard to be in the trash, or not to be.
    """
    found = await find_whiteboard(session, principal, whiteboard_id)
    if found is None:
        raise _not_found("Whiteboard not found")
    permissions.ensure_role(found.access, minimum)
    if in_trash is False and found.whiteboard.trashed_at is not None:
        raise _conflict("This whiteboard is in the trash")
    if in_trash is True and found.whiteboard.trashed_at is None:
        raise _conflict("This whiteboard is not in the trash")
    return found


def whiteboard_out(found: WhiteboardAccess) -> WhiteboardOut:
    board = found.whiteboard
    return WhiteboardOut(
        id=board.id,
        workspace_id=board.workspace_id,
        project_id=board.project_id,
        parent_page_id=board.readable_parent_id,
        position=board.position,
        title=board.title,
        icon=board.icon,
        level_rank=board.level_rank,
        version=board.version,
        has_preview=board.preview_type is not None,
        preview_pending=board.preview_type is None and board.has_preview_content,
        created_by_id=board.created_by_id,
        updated_by_id=board.updated_by_id,
        created_at=board.created_at,
        updated_at=board.updated_at,
        trashed_at=board.trashed_at,
        role=found.access.role,
    )


async def list_whiteboards(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[WhiteboardOut]:
    """The whiteboards of a project the caller can open, most recently changed first."""
    rows = await session.execute(
        visible_whiteboards(principal, project_id=project_id)
        .options(undefer(Whiteboard.icon))
        .where(Whiteboard.trashed_at.is_(None))
        .order_by(Whiteboard.updated_at.desc(), Whiteboard.id)
    )
    return [
        whiteboard_out(
            WhiteboardAccess(
                row.Whiteboard,
                ProjectAccess(
                    principal.user_id,
                    row.Whiteboard.workspace_id,
                    project_id,
                    row.role,
                    row.clearance_rank,
                ),
                principal,
            )
        )
        for row in rows
    ]


async def _fresh(
    session: AsyncSession,
    found: WhiteboardAccess,
    minimum: Role = Role.EDITOR,
    *,
    in_trash: bool | None = False,
    share: bool = False,
) -> WhiteboardAccess:
    """Lock the whiteboard until the transaction ends, then check the caller's access again.

    The check made before waiting for the lock can be out of date: another
    change may have raised, moved or trashed the whiteboard in the meantime.
    ``share`` takes a lock that only keeps those changes out, for a write that
    runs in a session of its own (the realtime room).
    """
    await session.execute(
        select(Whiteboard.id)
        .where(Whiteboard.id == found.whiteboard.id)
        .with_for_update(key_share=share, read=share)
    )
    return await get_whiteboard(
        session, found.principal, found.whiteboard.id, minimum, in_trash=in_trash
    )


async def lock_for_content(session: AsyncSession, found: WhiteboardAccess) -> WhiteboardAccess:
    """Before replacing the content of a whiteboard: wait for its changes, check again.

    No level change, move or trash runs between the check and the write, which
    the realtime room makes from a session of its own.
    """
    board = found.whiteboard
    project_id = board.project_id
    if not await permissions.lock_active_tenancy(session, board.workspace_id, project_id):
        raise _not_found("Whiteboard not found")
    fresh = await _fresh(session, found, share=True)
    if fresh.whiteboard.project_id != project_id:
        raise _conflict("The whiteboard was moved in the meantime: try again")
    return fresh


# --- The memory mirror ------------------------------------------------------


async def _text(session: AsyncSession, board: Whiteboard) -> str:
    return (
        await session.scalar(select(Whiteboard.content_text).where(Whiteboard.id == board.id)) or ""
    )


async def _mirror(
    session: AsyncSession, board: Whiteboard, text: str, writer: Provenance = UNKNOWN_WRITER
) -> None:
    """Make the memory item of the whiteboard equal to its current project, level and text.

    It follows every change of those in the transaction of the change, so the
    mirror is never visible to more people than the whiteboard.
    """
    await memory.mirror_page(
        session,
        page_id=board.id,
        project_id=board.project_id,
        level_rank=board.level_rank,
        title=board.title or None,
        body=text,
        author_user_id=board.created_by_id,
        writer=writer,
        updated_at=board.updated_at,
        source_type=MIRROR_SOURCE_TYPE,
        item_type=MIRROR_SOURCE_TYPE,
    )
    board.mirror_state = MirrorState.DONE
    board.mirror_requested_at = None
    await session.flush()


async def refresh_mirror(session: AsyncSession, whiteboard_id: uuid.UUID) -> bool:
    """Copy the stored text into the memory when it changed since: what the job does.

    Returns whether it did. Running it twice is harmless. The workspace is locked first,
    as the removal of a workspace does (``lock_workspace_of``).
    """
    of_board = select(Whiteboard.workspace_id).where(Whiteboard.id == whiteboard_id)
    if not await lock_workspace_of(session, of_board):
        return False
    board = (
        await session.execute(
            select(Whiteboard)
            .where(
                Whiteboard.id == whiteboard_id, permissions.active_project(Whiteboard.project_id)
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if board is None or board.mirror_state is not MirrorState.PENDING:
        return False
    if board.trashed_at is None:
        await _mirror(session, board, await _text(session, board))
    else:
        # In the trash the mirror is hidden; restoring the whiteboard brings it back current.
        board.mirror_state = MirrorState.DONE
        board.mirror_requested_at = None
        await session.flush()
    return True


async def stale_mirrors(session: AsyncSession, *, limit: int = 500) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(Whiteboard.id)
        .where(
            permissions.active_project(Whiteboard.project_id),
            Whiteboard.mirror_state == MirrorState.PENDING,
            Whiteboard.mirror_requested_at < func.now() - MIRROR_STALE_AFTER,
        )
        .limit(limit)
    )
    return list(rows)


async def enqueue_mirror(
    session: AsyncSession, whiteboard_id: uuid.UUID, *, delay: timedelta | None = None
) -> None:
    await jobs.enqueue(
        session,
        "whiteboards.mirror",
        whiteboard_id=whiteboard_id,
        idempotency_key=f"whiteboard-mirror:{whiteboard_id}",
        delay=delay,
    )


# --- Creating and changing --------------------------------------------------


async def breadcrumbs(
    session: AsyncSession, principal: Principal, board: Whiteboard
) -> list[PageBreadcrumb]:
    """The parent page and its ancestors the caller can open, from the root down."""
    if board.parent_page_id is None:
        return []
    return await pages.path_to(session, principal, board.project_id, board.parent_page_id)


async def _parent_page(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, project_id: uuid.UUID
) -> Page:
    """A page to nest a whiteboard under: one the caller can open, in the project, not trashed.

    Anything else is answered as a page that does not exist.
    """
    found = await pages.find_page(session, principal, page_id)
    if found is None or found.page.project_id != project_id or found.page.trashed_at is not None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "whiteboard.parent_not_found",
            "The page to put the whiteboard under was not found in this project",
        )
    if found.page.audience_id is not None:
        raise ApiError(409, "page.private_doc_only", "Only document pages can be private")
    if found.page.kind is PageKind.DATABASE:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "whiteboard.parent_not_allowed",
            "Only rows go inside a database",
        )
    return found.page


def _below_parent() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "whiteboard.level_below_parent",
        "A whiteboard cannot be less confidential than the page it is under",
    )


async def create_whiteboard(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    title: str,
    level_rank: int | None,
    icon: str | None = None,
    parent_page_id: uuid.UUID | None = None,
    principal: Principal | None = None,
) -> Whiteboard:
    """Create a whiteboard, at the top level or last under a page of the project.

    It takes the level of its page, or the default level of the project, unless
    told otherwise; never one below its page. Under a page the caller must be
    able to open that page (``principal``).
    """
    floor = None
    position = 0
    await pages.lock_tree(session, access.project_id)
    if parent_page_id is not None:
        if principal is None:
            raise ValueError("A whiteboard is put under a page on behalf of someone")
        parent = await _parent_page(session, principal, parent_page_id, access.project_id)
        floor = parent.level_rank
        position = await pages.next_position(session, access.project_id, parent.id)
    else:
        default = await session.scalar(
            select(Project.default_level_rank).where(
                Project.id == access.project_id, permissions.active_project(Project.id)
            )
        )
        if default is None:
            raise ApiError(404, "project.not_found", "Project not found")
    if level_rank is None:
        level_rank = floor if floor is not None else default
    else:
        if floor is not None and level_rank < floor:
            raise _below_parent()
        await ensure_level_exists(session, access.workspace_id, level_rank)
    permissions.ensure_can_assign_level(access, level_rank)
    board = Whiteboard(
        workspace_id=access.workspace_id,
        project_id=access.project_id,
        parent_page_id=parent_page_id,
        position=position,
        title=title,
        icon=icon,
        level_rank=level_rank,
        created_by_id=access.user_id,
        updated_by_id=access.user_id,
        updated_level_rank=level_rank,
        updated_by_agent=pages.agent_writer(session, access.user_id, level_rank),
    )
    session.add(board)
    await session.flush()
    await _mirror(session, board, "")
    await events.emit(
        session,
        "whiteboard.create",
        workspace_id=board.workspace_id,
        target_type="whiteboard",
        target_id=board.id,
        metadata={
            "project_id": board.project_id,
            "parent_page_id": parent_page_id,
            "level_rank": level_rank,
        },
        payload={"title": title},
    )
    return board


async def update_whiteboard(
    session: AsyncSession, found: WhiteboardAccess, changes: WhiteboardUpdate
) -> None:
    found = await _fresh(session, found)
    board = found.whiteboard
    renamed = "title" in changes.model_fields_set and changes.title != board.title
    icon_changed = "icon" in changes.model_fields_set and changes.icon != board.icon
    if not (renamed or icon_changed):
        return
    if renamed:
        board.title = changes.title
    if icon_changed:
        board.icon = changes.icon
    board.updated_at = datetime.now(UTC)
    board.updated_by_id = found.access.user_id
    board.updated_level_rank = board.level_rank
    board.updated_by_agent = pages.agent_writer(session, found.access.user_id, board.level_rank)
    await session.flush()
    if renamed:
        await _mirror(
            session,
            board,
            await _text(session, board),
            pages.memory_writer(session, found.principal.user_id, found.principal.token_id),
        )
        await events.emit(
            session,
            "whiteboard.rename",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
            payload={"title": board.title},
        )
    if icon_changed:
        await events.emit(
            session,
            "whiteboard.change_icon",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
        )


async def _image_ids(session: AsyncSession, whiteboard_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(WhiteboardImage.attachment_id).where(
                WhiteboardImage.whiteboard_id == whiteboard_id
            )
        )
    )


async def _images_changing(
    session: AsyncSession, whiteboard_id: uuid.UUID, level_rank: int
) -> list[uuid.UUID]:
    """The images of a whiteboard that are not at ``level_rank``."""
    rows = await session.scalars(
        select(WhiteboardImage.attachment_id)
        .join(Attachment, Attachment.id == WhiteboardImage.attachment_id)
        .where(
            WhiteboardImage.whiteboard_id == whiteboard_id,
            Attachment.level_rank != level_rank,
        )
    )
    return list(rows)


async def move_whiteboard(
    session: AsyncSession,
    principal: Principal,
    found: WhiteboardAccess,
    project_id: uuid.UUID | None = None,
    *,
    parent_page_id: uuid.UUID | None = None,
    before_id: uuid.UUID | None = None,
    dry_run: bool = False,
    confirm_widening: bool = False,
    history: MoveHistory | None = None,
    include_trashed: bool = False,
) -> tuple[bool, ContentMoveChange | None]:
    """Move a whiteboard under a page or to the top level, in its project or another one
    of the same workspace; returns whether who reads it changed, and who gains access.

    ``project_id`` None stays in the project. ``parent_page_id`` None is the top
    level; under a page the whiteboard is placed before ``before_id`` (a child
    of that page) or last, and raised to the page's level when that is higher.
    Another project needs the editor role there too; the images uploaded for the
    whiteboard go with it. As for pages, ``dry_run`` only previews, and a move
    that widens who reads it needs ``confirm_widening`` and a person at a browser.
    """
    receipt = history.receipt if history else None
    if receipt is not None:
        project_id, parent_page_id, before_id = (
            receipt.origin.project_id,
            receipt.origin.parent_id,
            receipt.origin.before_id,
        )
        confirm_widening = False
    source_project = found.whiteboard.project_id
    target_project = project_id or source_project
    # The tree first, then the whiteboard: the order of the page operations.
    await pages.lock_tree(session, source_project, target_project)
    if history is not None:
        await permissions.lock_membership(session, principal, found.whiteboard.workspace_id)
    found = await _fresh(session, found, in_trash=None if include_trashed else False)
    board = found.whiteboard
    if board.project_id != source_project:
        raise _conflict("The whiteboard was moved in the meantime: try again")
    access = found.access
    if target_project != board.project_id:
        access = await permissions.require_project_access(
            session, principal, target_project, Role.EDITOR
        )
        if access.workspace_id != board.workspace_id:
            raise _conflict("A whiteboard cannot be moved to another workspace")
    parent = None
    if parent_page_id is not None:
        parent = await _parent_page(session, principal, parent_page_id, target_project)
    if history is not None:
        before_id = await history.check(
            session,
            board,
            Location(project_id=target_project, parent_id=parent_page_id, before_id=before_id),
        )
    if before_id is not None and receipt is None:
        if parent is None or before_id == board.id:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "whiteboard.before_not_sibling",
                "The child to place the whiteboard before is not under the page",
            )
        before_id = await pages.sibling_before(
            session, principal, before_id, target_project, parent.id
        )
    level = max(board.level_rank, parent.level_rank if parent is not None else board.level_rank)
    permissions.ensure_can_assign_level(access, board.level_rank)
    change = None
    if target_project != board.project_id:
        await dependencies.check_place(
            session, principal, board.id, board.workspace_id, target_project, level
        )
        change = await move_change(
            session, board.workspace_id, board.project_id, target_project, {level}, 1
        )
    if dry_run:
        return False, change
    ensure_widening_confirmed(
        principal, change, confirm_widening, "whiteboard.widening_confirmation_required"
    )
    origin = {"project_id": board.project_id, "parent_page_id": board.parent_page_id}
    old_level = board.level_rank
    # One statement: the parent page must always be in the project of the whiteboard.
    board.project_id = target_project
    board.parent_page_id = parent_page_id
    board.level_rank = level
    if parent is None:
        board.position = 0
    await session.flush()
    if parent is not None:
        if board.trashed_at is not None or (include_trashed and before_id is None):
            board.position = await pages.next_position(session, target_project, parent.id)
        else:
            await pages.place(session, target_project, parent.id, board.id, before_id)
            await session.refresh(board, ["position"])
    widened = target_project != origin["project_id"] or level != old_level
    if widened:
        await storage.align_attachments(
            session,
            await _image_ids(session, board.id),
            project_id=target_project,
            level_rank=level,
        )
        if board.trashed_at is None:
            await _mirror(
                session,
                board,
                await _text(session, board),
                pages.memory_writer(session, found.principal.user_id, found.principal.token_id),
            )
    if origin != {"project_id": target_project, "parent_page_id": parent_page_id}:
        await events.emit(
            session,
            "whiteboard.move",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
            metadata={
                "from": origin,
                "to": {"project_id": target_project, "parent_page_id": parent_page_id},
                "gained_access": change.gained_total if change is not None else 0,
            },
        )
    elif parent_page_id is not None:
        await events.emit(
            session,
            "whiteboard.reorder",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
        )
    if level != old_level:
        await events.emit(
            session,
            "whiteboard.change_level",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
            metadata={"from": old_level, "to": level, "reason": "move"},
        )
    if history is not None:
        await history.finish(session, board)
    return widened, change


# --- Confidentiality level --------------------------------------------------


async def _audience(
    session: AsyncSession, board: Whiteboard, low: int, high: int
) -> list[WhiteboardAudienceMember]:
    """Members who reach the project of the whiteboard with a clearance in ``[low, high)``."""
    overview = permissions.workspace_access_overview(board.workspace_id).subquery()
    rows = await session.execute(
        select(User.id, User.name)
        .join(overview, overview.c.user_id == User.id)
        .where(
            overview.c.project_id == board.project_id,
            overview.c.clearance_rank >= low,
            overview.c.clearance_rank < high,
        )
        .order_by(User.name, User.id)
    )
    return [WhiteboardAudienceMember(user_id=row.id, name=row.name) for row in rows]


async def change_level(
    session: AsyncSession,
    principal: Principal,
    found: WhiteboardAccess,
    level_rank: int,
    *,
    confirm_lowering: bool,
    dry_run: bool,
) -> tuple[WhiteboardLevelChange, bool]:
    """Change the level of a whiteboard; returns the outcome and whether it changed.

    The memory mirror and the images uploaded for the whiteboard change level
    with it, in the same transaction, so that whoever can open the whiteboard sees
    its images. Lowering widens the audience and must be confirmed: ``dry_run``
    returns who would gain access, and how many images come along, without
    changing anything.
    """
    found = await _fresh(session, found)
    board = found.whiteboard
    old = board.level_rank
    await ensure_level_exists(session, board.workspace_id, level_rank)
    permissions.ensure_can_assign_level(found.access, level_rank)
    lowering = level_rank < old
    if lowering:
        await dependencies.check_place(
            session, principal, board.id, board.workspace_id, board.project_id, level_rank
        )
    if lowering and board.parent_page_id is not None:
        floor = await session.scalar(select(Page.level_rank).where(Page.id == board.parent_page_id))
        if floor is not None and level_rank < floor:
            raise _below_parent()
    audience = await _audience(session, board, min(old, level_rank), max(old, level_rank))
    images = await _images_changing(session, board.id, level_rank)
    applied = not dry_run and level_rank != old
    if applied:
        if lowering and not confirm_lowering:
            raise _conflict(
                "Lowering the level lets more people open the whiteboard: confirm it explicitly"
            )
        if lowering:
            permissions.ensure_browser_session(principal)
        board.level_rank = level_rank
        await session.flush()
        await storage.set_attachment_level(session, images, level_rank=level_rank)
        await _mirror(
            session,
            board,
            await _text(session, board),
            pages.memory_writer(session, found.principal.user_id, found.principal.token_id),
        )
        await events.emit(
            session,
            "whiteboard.change_level",
            workspace_id=board.workspace_id,
            target_type="whiteboard",
            target_id=board.id,
            metadata={
                "from": old,
                "to": level_rank,
                "gained_access": len(audience) if lowering else 0,
                "lost_access": 0 if lowering else len(audience),
                "images": len(images),
            },
        )
    outcome = WhiteboardLevelChange(
        applied=applied,
        from_rank=old,
        to_rank=level_rank,
        gained_access=audience if lowering else [],
        lost_access=[] if lowering else audience,
        images=len(images),
        whiteboard=whiteboard_out(found),
    )
    return outcome, applied


# --- Trash ------------------------------------------------------------------


async def trash_whiteboard(session: AsyncSession, found: WhiteboardAccess) -> None:
    """Move a whiteboard to the trash, where it stays for `TRASH_RETENTION`."""
    found = await _fresh(session, found)
    board = found.whiteboard
    board.trashed_at = datetime.now(UTC)
    await session.flush()
    await memory.remove_page_mirror(session, board.id)
    await events.emit(
        session,
        "whiteboard.trash",
        workspace_id=board.workspace_id,
        target_type="whiteboard",
        target_id=board.id,
    )


async def restore_whiteboard(session: AsyncSession, found: WhiteboardAccess) -> None:
    """Take a whiteboard out of the trash; its memory mirror comes back with the current text."""
    found = await _fresh(session, found, in_trash=True)
    board = found.whiteboard
    if board.parent_page_id is not None:
        parent_trashed = await session.scalar(
            select(Page.trashed_at).where(Page.id == board.parent_page_id)
        )
        if parent_trashed is not None:
            # Like a sub-page whose parent is still in the trash: back at the top level.
            board.parent_page_id = None
            board.position = 0
    board.trashed_at = None
    await session.flush()
    await _mirror(
        session,
        board,
        await _text(session, board),
        pages.memory_writer(session, found.principal.user_id, found.principal.token_id),
    )
    await events.emit(
        session,
        "whiteboard.restore",
        workspace_id=board.workspace_id,
        target_type="whiteboard",
        target_id=board.id,
    )


async def list_trash(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[WhiteboardTrashed]:
    """Trashed whiteboards the caller can open, newest first.

    A whiteboard trashed together with its page is not listed: it comes back
    with the page, as a sub-page does.
    """
    rows = await session.execute(
        visible_whiteboards(principal, project_id=project_id)
        .options(undefer(Whiteboard.icon))
        .outerjoin(Page, Page.id == Whiteboard.parent_page_id)
        .where(
            Whiteboard.trashed_at.is_not(None),
            Page.trashed_at.is_distinct_from(Whiteboard.trashed_at),
        )
        .order_by(Whiteboard.trashed_at.desc(), Whiteboard.id)
    )
    return [
        WhiteboardTrashed(
            id=board.id,
            project_id=board.project_id,
            title=board.title,
            icon=board.icon,
            level_rank=board.level_rank,
            trashed_at=board.trashed_at,
            purge_at=board.trashed_at + TRASH_RETENTION,
        )
        for board in (row.Whiteboard for row in rows)
    ]


async def _record_purge(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    whiteboard_id: uuid.UUID,
    reason: str,
    writer: Provenance = UNKNOWN_WRITER,
) -> None:
    await memory.remove_page_mirror(session, whiteboard_id, purge=True, writer=writer)
    await events.emit(
        session,
        "whiteboard.purge",
        workspace_id=workspace_id,
        target_type="whiteboard",
        target_id=whiteboard_id,
        metadata={"reason": reason},
    )


async def purge_whiteboard(session: AsyncSession, found: WhiteboardAccess) -> None:
    """Delete a trashed whiteboard, its memory mirror and its images for good.

    The images go with ``syna.storage.service.purge_attachments`` once the
    transaction is committed.
    """
    board = (await _fresh(session, found, Role.ADMIN, in_trash=True)).whiteboard
    await hold.ensure_not_held(session, board.workspace_id)
    images = await _image_ids(session, board.id)
    await session.execute(delete(Whiteboard).where(Whiteboard.id == board.id))
    await _record_purge(
        session,
        board.workspace_id,
        board.id,
        "manual",
        pages.memory_writer(session, found.principal.user_id, found.principal.token_id),
    )
    await storage.purge_attachments(session, images)


async def purge_expired_trash(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete for good the whiteboards trashed more than `TRASH_RETENTION` ago, with their images.

    For a scheduler; the caller commits. Returns the number of whiteboards deleted.
    """
    cutoff = (now or datetime.now(UTC)) - TRASH_RETENTION
    eligible = (
        Whiteboard.trashed_at < cutoff,
        permissions.active_project(Whiteboard.project_id),
        hold.not_held(Whiteboard.workspace_id),
    )
    expired = select(Whiteboard.id).where(*eligible)
    images = list(
        await session.scalars(
            select(WhiteboardImage.attachment_id).where(WhiteboardImage.whiteboard_id.in_(expired))
        )
    )
    rows = (
        await session.execute(
            delete(Whiteboard).where(*eligible).returning(Whiteboard.id, Whiteboard.workspace_id)
        )
    ).all()
    for row in rows:
        await _record_purge(session, row.workspace_id, row.id, "expired")
    await storage.purge_attachments(session, images)
    return len(rows)


# --- Stored content ---------------------------------------------------------


async def store_content(
    session: AsyncSession,
    whiteboard_id: uuid.UUID,
    *,
    state: bytes,
    text: str,
    snapshot: dict[str, Any],
    editor_id: uuid.UUID | None,
    agent_revision: pages.AgentRevision | None = None,
) -> int | None:
    """Store the document of a whiteboard with what was derived from it; returns the new version.

    When the text changed, the memory mirror is marked pending and a job copies
    it a little later (`MIRROR_DELAY`), so that drawing does not rewrite the
    memory at every pause. Returns None when the whiteboard is gone.
    """
    board = (
        await session.execute(
            select(
                Whiteboard.workspace_id,
                Whiteboard.version,
                Whiteboard.content_text,
                Whiteboard.trashed_at,
                Whiteboard.level_rank,
            )
            .where(Whiteboard.id == whiteboard_id)
            # Not a key update: a replacement of the scene holds a key share lock meanwhile.
            .with_for_update(key_share=True)
        )
    ).one_or_none()
    if board is None:
        return None
    await validate_image_references(session, whiteboard_id, snapshot.get("files", {}))
    version = board.version + 1
    text_changed = text != board.content_text
    values: dict[str, Any] = {
        "state": state,
        "content_text": text,
        "content_json": snapshot,
        "version": version,
        "preview": None,
        "preview_type": None,
        "updated_at": datetime.now(UTC),
        **await pages.content_writer(session, editor_id, board.level_rank, agent_revision),
    }
    pending = text_changed and board.trashed_at is None
    if pending:
        values |= {"mirror_state": MirrorState.PENDING, "mirror_requested_at": func.now()}
    await session.execute(
        update(Whiteboard)
        .where(Whiteboard.id == whiteboard_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await replace_references(session, whiteboard_id, snapshot)
    if snapshot.get("elements") and board.trashed_at is None:
        await enqueue_preview(session, whiteboard_id, delay=PREVIEW_DELAY)
    if pending:
        await enqueue_mirror(session, whiteboard_id, delay=MIRROR_DELAY)
    await events.emit(
        session,
        "whiteboard.change_content",
        workspace_id=board.workspace_id,
        target_type="whiteboard",
        target_id=whiteboard_id,
        actor_user_id=editor_id,
        payload={"text": text, "text_changed": text_changed, "version": version},
        # A signal between domains, emitted every few seconds while a whiteboard is edited.
        audit=False,
    )
    return version


def _reference_of(card: document.Card) -> tuple[ReferenceTarget, uuid.UUID]:
    kind = ReferenceTarget.WHITEBOARD if card.kind == "whiteboard" else ReferenceTarget.PAGE
    return kind, card.id


async def replace_references(
    session: AsyncSession, whiteboard_id: uuid.UUID, snapshot: dict[str, Any] | None
) -> None:
    """Make the stored targets of a whiteboard's cards equal to the ones of its scene.

    Every store of the document comes through here (realtime, scene replacement,
    sample content), so the rows follow every change of the scene. A card for
    the whiteboard itself is not a reference, as a page never links to itself.
    """
    elements = (snapshot or {}).get("elements")
    found = document.cards(elements if isinstance(elements, list) else [])
    wanted = [_reference_of(card) for card in found if card.id != whiteboard_id]
    kept = set(wanted[:MAX_REFERENCES])
    stored = (
        await session.execute(
            select(
                WhiteboardReference.id,
                WhiteboardReference.target_type,
                WhiteboardReference.target_id,
            ).where(WhiteboardReference.whiteboard_id == whiteboard_id)
        )
    ).all()
    gone = [row.id for row in stored if (row.target_type, row.target_id) not in kept]
    if gone:
        await session.execute(delete(WhiteboardReference).where(WhiteboardReference.id.in_(gone)))
    new = kept - {(row.target_type, row.target_id) for row in stored}
    if new:
        await session.execute(
            insert(WhiteboardReference)
            .values(
                [
                    {"whiteboard_id": whiteboard_id, "target_type": kind, "target_id": target}
                    for kind, target in sorted(new)
                ]
            )
            .on_conflict_do_nothing()
        )


async def add_image(session: AsyncSession, found: WhiteboardAccess, attachment: Attachment) -> None:
    """Bind an uploaded image to the whiteboard, in its project and at its level as they are now.

    The upload is stored before this lock is taken: the whiteboard may have
    been moved or changed level meanwhile.
    """
    board = (await _fresh(session, found)).whiteboard
    attachment.project_id = board.project_id
    attachment.level_rank = board.level_rank
    session.add(WhiteboardImage(whiteboard_id=board.id, attachment_id=attachment.id))
    await session.flush()


async def _matching_images(
    session: AsyncSession, whiteboard_id: uuid.UUID, attachment_ids: set[uuid.UUID]
) -> dict[uuid.UUID, Attachment]:
    """Only live attachments owned by the board and readable at exactly its scope."""
    rows = await session.scalars(
        select(Attachment)
        .join(WhiteboardImage, WhiteboardImage.attachment_id == Attachment.id)
        .join(Whiteboard, Whiteboard.id == WhiteboardImage.whiteboard_id)
        .where(
            Whiteboard.id == whiteboard_id,
            Attachment.id.in_(attachment_ids),
            Attachment.workspace_id == Whiteboard.workspace_id,
            Attachment.project_id == Whiteboard.project_id,
            Attachment.level_rank == Whiteboard.level_rank,
            Attachment.trashed_at.is_(None),
            Attachment.content_type.in_(preview.IMAGE_TYPES),
        )
    )
    return {row.id: row for row in rows}


def _image_reference_error() -> ApiError:
    return ApiError(422, "whiteboard.invalid_image", "The image must belong to this whiteboard.")


async def _resolved_images(
    session: AsyncSession, whiteboard_id: uuid.UUID, files: dict[str, Any]
) -> dict[str, Attachment]:
    ids = {}
    for key, ref in files.items():
        try:
            ids[key] = uuid.UUID(ref["attachmentId"])
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not ids:
        return {}
    images = await _matching_images(session, whiteboard_id, set(ids.values()))
    return {
        key: image
        for key, image_id in ids.items()
        if (image := images.get(image_id)) is not None
        and files[key].get("mimeType") == image.content_type
    }


async def validate_image_references(
    session: AsyncSession, whiteboard_id: uuid.UUID, files: dict[str, Any]
) -> None:
    if len(await _resolved_images(session, whiteboard_id, files)) != len(files):
        raise _image_reference_error()


async def prune_stale_images(session: AsyncSession, whiteboard_id: uuid.UUID, doc: Doc) -> bool:
    files = document.file_references(doc)
    stale = files.keys() - (await _resolved_images(session, whiteboard_id, files)).keys()
    if not stale:
        return False
    document.remove_file_references(doc, stale)
    return True


async def lock_image_board(session: AsyncSession, attachment_id: uuid.UUID) -> uuid.UUID | None:
    # Moves and content writes lock the board before touching its attachments.
    return await session.scalar(
        select(Whiteboard.id)
        .join(WhiteboardImage)
        .where(WhiteboardImage.attachment_id == attachment_id)
        .with_for_update(of=Whiteboard, key_share=True)
    )


async def repair_image_scene(
    session: AsyncSession, whiteboard_id: uuid.UUID, editor_id: uuid.UUID
) -> bool:
    state = await session.scalar(select(Whiteboard.state).where(Whiteboard.id == whiteboard_id))
    doc = document.load(state)
    if not await prune_stale_images(session, whiteboard_id, doc):
        return False
    text, snapshot = document.derive(doc)
    await store_content(
        session,
        whiteboard_id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=editor_id,
    )
    return True


class _ImageUpload:
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self.chunks = chunks

    async def read(self, size: int = -1) -> bytes:
        return await anext(self.chunks, b"")


async def copy_image(
    session: AsyncSession, found: WhiteboardAccess, source_id: uuid.UUID
) -> Attachment:
    found = await _fresh(session, found)
    board = found.whiteboard
    source, _ = await storage.get_visible(session, found.principal, source_id, lock=True)
    # A shared project and a source at or below the board's level cover all board readers.
    if (
        source.project_id != board.project_id
        or source.level_rank is None
        or source.level_rank > board.level_rank
    ):
        raise ApiError(
            403, "whiteboard.image_scope", "The image is outside the board's access scope."
        )
    if source.content_type not in preview.IMAGE_TYPES:
        raise ApiError(415, "whiteboard.image_type", "The attachment is not a supported image.")
    try:
        chunks = await get_storage().open(source.storage_key)
    except BlobNotFound as exc:
        raise ApiError(404, "attachment.content_missing", "The image file is missing.") from exc
    attachment = await storage.create_attachment(
        session,
        found.access,
        _ImageUpload(chunks),
        file_name=source.file_name,
        content_type=source.content_type,
        level_rank=board.level_rank,
        purpose=AttachmentPurpose.WHITEBOARD,
    )
    await add_image(session, found, attachment)
    return attachment


# --- Preview ----------------------------------------------------------------


async def enqueue_preview(
    session: AsyncSession, whiteboard_id: uuid.UUID, *, delay: timedelta | None = None
) -> None:
    await jobs.enqueue(
        session,
        "whiteboards.render_preview",
        whiteboard_id=whiteboard_id,
        idempotency_key=f"whiteboard-preview:{whiteboard_id}",
        delay=delay,
    )


def missing_preview():
    return (
        Whiteboard.preview_type.is_(None),
        Whiteboard.trashed_at.is_(None),
        Whiteboard.has_preview_content,
    )


async def resume_pending(session: AsyncSession, event: events.Event) -> None:
    scope = [
        Whiteboard.workspace_id == event.workspace_id,
        permissions.active_project(Whiteboard.project_id),
    ]
    if event.action == "project.restore":
        scope.append(Whiteboard.project_id == event.target_id)
    mirrors = select(Whiteboard.id).where(*scope, Whiteboard.mirror_state == MirrorState.PENDING)
    for board_id in await session.scalars(mirrors):
        await enqueue_mirror(session, board_id)
    previews = select(Whiteboard.id).where(*scope, *missing_preview())
    for board_id in await session.scalars(previews):
        await enqueue_preview(session, board_id)


events.subscribe(resume_pending, actions=("workspace.restore", "project.restore"))


async def set_preview(
    session: AsyncSession,
    found: WhiteboardAccess,
    *,
    data: bytes,
    content_type: str,
    version: int,
    scene_hash: str,
) -> None:
    # _fresh holds the row lock through the scene check and the preview write.
    found = await _fresh(session, found)
    current = Whiteboard.id == found.whiteboard.id, Whiteboard.version == version
    row = (await session.execute(select(Whiteboard.content_json).where(*current))).one_or_none()
    if row is None or document.scene_hash(row.content_json) != scene_hash:
        raise ApiError(409, "whiteboard.preview_conflict", "The whiteboard has changed.")
    await validate_image_references(
        session, found.whiteboard.id, (row.content_json or {}).get("files", {})
    )
    await session.execute(
        update(Whiteboard)
        .where(*current)
        .values(preview=data, preview_type=content_type)
        .execution_options(synchronize_session=False)
    )


async def refresh_preview(session: AsyncSession, whiteboard_id: uuid.UUID) -> None:
    """Fill a missing preview for the latest stored scene."""
    of_board = select(Whiteboard.workspace_id).where(Whiteboard.id == whiteboard_id)
    if not await lock_workspace_of(session, of_board):
        return
    pending = (
        permissions.active_project(Whiteboard.project_id),
        Whiteboard.id == whiteboard_id,
        Whiteboard.preview_type.is_(None),
        Whiteboard.trashed_at.is_(None),
    )
    row = (
        await session.execute(select(Whiteboard.version, Whiteboard.content_json).where(*pending))
    ).one_or_none()
    if row is None:
        return
    snapshot = row.content_json or {}
    files = snapshot.get("files", {})
    used = {
        file_id
        for element in preview.elements(snapshot)
        if element.get("type") == "image" and isinstance(file_id := element.get("fileId"), str)
    }
    attachments = await _resolved_images(
        session, whiteboard_id, {key: ref for key, ref in files.items() if key in used}
    )
    unique = {image.id: image for image in attachments.values()}
    urls: dict[uuid.UUID, str] = {}
    if unique:
        # Measure the SVG markup before allocating room for the embedded data URLs.
        template = preview.render(
            snapshot, images={key: str(image.id) for key, image in attachments.items()}
        )
        budget = (PREVIEW_MAX_BYTES - len(template or b"")) // len(unique)
        for attachment in unique.values():
            if budget < 128:
                break
            try:
                chunks = await get_storage().open(attachment.storage_key)
                data = b"".join([chunk async for chunk in chunks])
            except BlobNotFound:
                continue
            url = await asyncio.to_thread(preview.image_url, data, attachment.content_type, budget)
            if url is not None:
                urls[attachment.id] = url
    data = preview.render(
        snapshot,
        images={key: urls[image.id] for key, image in attachments.items() if image.id in urls},
    )
    if data is None:
        return
    await session.execute(
        update(Whiteboard)
        .where(*pending, Whiteboard.version == row.version)
        .values(preview=data, preview_type=preview.SVG_TYPE)
    )


async def get_preview(
    session: AsyncSession, found: WhiteboardAccess, *, outline: bool = False
) -> tuple[bytes, str] | None:
    row = (
        await session.execute(
            visible_whiteboards(found.principal)
            .with_only_columns(Whiteboard.preview, Whiteboard.preview_type, Whiteboard.content_json)
            .where(Whiteboard.id == found.whiteboard.id, Whiteboard.trashed_at.is_(None))
        )
    ).one_or_none()
    if row is not None:
        if row.preview is not None and row.preview_type is not None:
            try:
                await validate_image_references(
                    session, found.whiteboard.id, (row.content_json or {}).get("files", {})
                )
            except ApiError:
                pass
            else:
                return row.preview, row.preview_type
        if outline and (data := preview.render(row.content_json, outline=True)) is not None:
            return data, preview.SVG_TYPE
    return None


# --- Following the pages ----------------------------------------------------


async def _purge_detached(
    session: AsyncSession, whiteboard_ids: list[uuid.UUID], reason: str, writer: Provenance
) -> None:
    """Delete the whiteboards a page purge detached, with their images and mirrors."""
    images = list(
        await session.scalars(
            select(WhiteboardImage.attachment_id).where(
                WhiteboardImage.whiteboard_id.in_(whiteboard_ids)
            )
        )
    )
    rows = (
        await session.execute(
            delete(Whiteboard)
            .where(Whiteboard.id.in_(whiteboard_ids))
            .returning(Whiteboard.id, Whiteboard.workspace_id)
        )
    ).all()
    for row in rows:
        await _record_purge(session, row.workspace_id, row.id, reason, writer)
    await storage.purge_attachments(session, images)


async def _follow_pages(session: AsyncSession, event: events.Event) -> None:
    """Bring the whiteboards a page change carried along in step, in its transaction.

    The page service changed their rows (trash, restore, level, project); their
    memory mirrors and images follow here, and their realtime rooms check their
    clients again once the change is committed.
    """
    ids = [uuid.UUID(str(value)) for value in event.payload.get("whiteboard_ids") or ()]
    if not ids:
        return
    writer = pages.memory_writer(session, event.actor_user_id, event.actor_token_id)
    if event.action == "page.purge":
        await _purge_detached(session, ids, str(event.metadata.get("reason") or "manual"), writer)
        return
    await session.flush()
    boards = await session.scalars(
        select(Whiteboard)
        .where(Whiteboard.id.in_(ids))
        .order_by(Whiteboard.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for board in boards:
        if event.action in ("page.move", "page.change_level"):
            await storage.align_attachments(
                session,
                await _image_ids(session, board.id),
                project_id=board.project_id,
                level_rank=board.level_rank,
            )
        if board.trashed_at is None:
            await _mirror(session, board, await _text(session, board), writer)
        else:
            await memory.remove_page_mirror(session, board.id)

    def recheck() -> None:
        from syna.whiteboards.realtime import rooms

        rooms.recheck(ids)

    after_outer_commit(session, f"whiteboards-recheck:{uuid.uuid4()}", recheck)


events.subscribe(
    _follow_pages,
    actions=("page.trash", "page.restore", "page.move", "page.change_level", "page.purge"),
)
