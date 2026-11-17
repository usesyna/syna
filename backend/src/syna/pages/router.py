"""Pages: tree, content, levels, trash, revisions and the realtime endpoint."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, WebSocket, status
from sqlalchemy import select

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.pages import document, realtime, service
from syna.pages.models import Page, PageKind, PageRevision, PageRevisionKind
from syna.pages.realtime import rooms
from syna.pages.schemas import (
    PageContent,
    PageContentUpdate,
    PageCreate,
    PageLevelChange,
    PageLevelUpdate,
    PageMove,
    PageNode,
    PageOut,
    PageRevisionCreate,
    PageRevisionDetail,
    PageRevisionOut,
    PageUpdate,
    TrashedPage,
)
from syna.pages.service import PageAccess
from syna.permissions import ProjectAccess, require_project_role
from syna.workspaces.models import Role

router = APIRouter(tags=["pages"])


def _page(
    minimum: Role = Role.VIEWER, *, in_trash: bool | None = None
) -> Callable[..., Awaitable[PageAccess]]:
    """Dependency for routes with a ``page_id`` path parameter."""

    async def dependency(
        page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> PageAccess:
        return await service.get_page(session, principal, page_id, minimum, in_trash=in_trash)

    return dependency


AsProjectMember = Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))]
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]
Readable = Annotated[PageAccess, Depends(_page())]
Editable = Annotated[PageAccess, Depends(_page(Role.EDITOR, in_trash=False))]
Trashed = Annotated[PageAccess, Depends(_page(Role.EDITOR, in_trash=True))]
Purgeable = Annotated[PageAccess, Depends(_page(Role.ADMIN, in_trash=True))]


def _require_doc(found: PageAccess) -> None:
    if found.page.kind is not PageKind.DOC:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only the content of a doc page can be replaced over HTTP"
        )


# --- Tree -------------------------------------------------------------------


@router.get("/projects/{project_id}/pages")
async def list_pages(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> list[PageNode]:
    """Root pages of the project. Children are loaded page by page."""
    return await service.list_children(
        session, principal, project_id=access.project_id, parent_id=None
    )


@router.post("/projects/{project_id}/pages", status_code=status.HTTP_201_CREATED)
async def create_page(
    payload: PageCreate, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Create a page. Its level defaults to the parent's, or to the project's at the root."""
    page = await service.create_page(
        session,
        principal,
        access,
        title=payload.title,
        kind=payload.kind,
        icon=payload.icon,
        parent_id=payload.parent_id,
        level_rank=payload.level_rank,
    )
    await session.commit()
    return await service.page_out(session, principal, page.id)


@router.get("/pages/{page_id}")
async def get_page(found: Readable, principal: PrincipalDep, session: SessionDep) -> PageOut:
    return await service.page_out(session, principal, found.page.id)


@router.get("/pages/{page_id}/children")
async def list_page_children(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> list[PageNode]:
    """Children the caller can open. Others are left out without a trace."""
    return await service.list_children(
        session, principal, project_id=found.page.project_id, parent_id=found.page.id
    )


@router.patch("/pages/{page_id}")
async def update_page(
    payload: PageUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Rename the page or change its icon."""
    await service.update_page(session, found, payload.model_dump(exclude_unset=True))
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


@router.put("/pages/{page_id}/level")
async def change_page_level(
    payload: PageLevelUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageLevelChange:
    """Change the confidentiality level, or preview the change with ``dry_run``.

    Lowering lets more people open the page: it needs ``confirm_lowering`` and
    is recorded in the audit log with the number of people who gained access.
    """
    outcome, changed = await service.change_level(
        session,
        principal,
        found,
        payload.level_rank,
        confirm_lowering=payload.confirm_lowering,
        dry_run=payload.dry_run,
    )
    await session.commit()
    rooms.recheck(changed)
    return outcome


@router.post("/pages/{page_id}/move")
async def move_page(
    payload: PageMove, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Move the page with its subtree, or reorder it among its siblings.

    The target is in the same workspace; another project needs the editor role
    there too. Under a more confidential parent the page is raised to its level.
    """
    affected = await service.move_page(
        session,
        principal,
        found,
        project_id=payload.project_id,
        parent_id=payload.parent_id,
        before_id=payload.before_id,
    )
    await session.commit()
    rooms.recheck(affected)
    return await service.page_out(session, principal, found.page.id)


# --- Trash ------------------------------------------------------------------


@router.delete("/pages/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def trash_page(found: Editable, session: SessionDep) -> None:
    """Move the page and its subtree to the trash, where they stay for 30 days."""
    trashed = await service.trash_page(session, found)
    await session.commit()
    rooms.recheck(trashed)


@router.post("/pages/{page_id}/restore")
async def restore_page(found: Trashed, principal: PrincipalDep, session: SessionDep) -> PageOut:
    """Take the page out of the trash together with the subtree trashed with it."""
    await service.restore_page(session, found)
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


@router.post("/pages/{page_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
async def purge_page(found: Purgeable, session: SessionDep) -> None:
    """Delete a trashed page and its subtree for good."""
    await service.purge_page(session, found)
    await session.commit()


@router.get("/projects/{project_id}/trash")
async def list_trashed_pages(
    access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> list[TrashedPage]:
    """Trashed pages of the project, newest first: one entry per subtree trashed together."""
    return await service.list_trash(session, principal, access.project_id)


# --- Content ----------------------------------------------------------------


async def _content(session: SessionDep, page_id: uuid.UUID) -> PageContent:
    row = (
        await session.execute(
            select(Page.version, Page.content_text, Page.content_json).where(Page.id == page_id)
        )
    ).one()
    return PageContent(version=row.version, text=row.content_text, content=row.content_json)


@router.get("/pages/{page_id}/content")
async def get_page_content(found: Readable, session: SessionDep) -> PageContent:
    """The content as stored, including what connected editors typed until now."""
    await rooms.flush(found.page.id)
    return await _content(session, found.page.id)


@router.put("/pages/{page_id}/content")
async def update_page_content(
    payload: PageContentUpdate, found: Editable, session: SessionDep
) -> PageContent:
    """Replace the content of a doc page with plain text, one paragraph per line.

    ``base_version`` is the version the caller read: when the page changed
    since, nothing is written and the answer is 409. Connected editors see the
    new content at once.
    """
    _require_doc(found)
    found = await service.lock_for_content(session, found)
    try:
        await rooms.update_text(
            found.page.id,
            payload.text,
            base_version=payload.base_version,
            editor_id=found.access.user_id,
        )
    except realtime.VersionConflict as conflict:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The page changed since version {payload.base_version}: it is now at version "
            f"{conflict.version}. Read it again before writing.",
        ) from conflict
    except realtime.PageGone as gone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found") from gone
    return await _content(session, found.page.id)


# --- Revisions --------------------------------------------------------------


@router.get("/pages/{page_id}/revisions")
async def list_page_revisions(found: Readable, session: SessionDep) -> list[PageRevisionOut]:
    """Past states of the page, newest first.

    A revision kept while the page was more confidential than the caller's
    clearance is left out without a trace.
    """
    return await service.list_revisions(session, found.principal, found.page.id)


@router.post("/pages/{page_id}/revisions", status_code=status.HTTP_201_CREATED)
async def save_page_version(
    payload: PageRevisionCreate, found: Editable, session: SessionDep
) -> PageRevisionOut:
    """Save a version: keep the current content as a revision, with an optional label."""
    await rooms.flush(found.page.id)
    revision = await service.save_version(session, found, payload.label)
    await session.commit()
    return service.revision_out(
        *await service.get_revision(session, found.principal, found.page.id, revision.id)
    )


@router.get("/pages/{page_id}/revisions/{revision_id}")
async def get_page_revision(
    revision_id: uuid.UUID, found: Readable, session: SessionDep
) -> PageRevisionDetail:
    revision, created_by_name, restored_from_shown = await service.get_revision(
        session, found.principal, found.page.id, revision_id
    )
    text, content = "", None
    if found.page.kind is PageKind.DOC:
        text, content = document.derive(document.load(revision.state))
    return PageRevisionDetail(
        **service.revision_out(revision, created_by_name, restored_from_shown).model_dump(),
        text=text,
        content=content,
    )


@router.post(
    "/pages/{page_id}/revisions/{revision_id}/restore", status_code=status.HTTP_201_CREATED
)
async def restore_page_revision(
    revision_id: uuid.UUID, found: Editable, session: SessionDep
) -> PageRevisionOut:
    """Make the page equal to a revision. Returns the new revision that records it.

    Nothing is lost: what the page held is kept as a revision first. A
    revision kept while the page was more confidential brings the page back
    to that level first (an ordinary, audited raise): restoring never shows
    old content to more people than could read it.
    """
    _require_doc(found)
    revision, _, _ = await service.get_revision(
        session, found.principal, found.page.id, revision_id
    )
    state, level_rank = revision.state, revision.level_rank
    if level_rank > found.page.level_rank:
        _, changed = await service.change_level(
            session, found.principal, found, level_rank, confirm_lowering=False, dry_run=False
        )
        await session.commit()
        rooms.recheck(changed)
    found = await service.lock_for_content(session, found)
    if level_rank > found.page.level_rank:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The page was made less confidential in the meantime: try again",
        )
    try:
        await rooms.restore(
            found.page.id,
            state,
            revision_id=revision_id,
            editor_id=found.access.user_id,
        )
    except realtime.PageGone as gone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found") from gone
    restored = await session.scalar(
        select(PageRevision.id)
        .where(
            PageRevision.page_id == found.page.id,
            PageRevision.kind == PageRevisionKind.RESTORE,
            PageRevision.restored_from_id == revision.id,
        )
        .order_by(PageRevision.created_at.desc())
        .limit(1)
    )
    return service.revision_out(
        *await service.get_revision(session, found.principal, found.page.id, restored)
    )


# --- Realtime ---------------------------------------------------------------


@router.websocket("/realtime/pages/{page_id}")
async def collaborate_on_page(websocket: WebSocket, page_id: uuid.UUID) -> None:
    """Yjs sync and awareness for one page, as spoken by the ``y-websocket`` provider."""
    await realtime.serve(websocket, page_id)
