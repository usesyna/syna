"""Pages: tree, content, levels, trash, revisions and the realtime endpoint."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, WebSocket, status
from pycrdt import Doc
from sqlalchemy import select

from syna import change_history, errors
from syna.audiences.models import Audience
from syna.auth.principal import PrincipalDep, SessionPrincipalDep, still_valid
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError
from syna.html_pages import document as html_document
from syna.html_pages import service as html_pages
from syna.memory import derivations
from syna.memory.access import get_readable
from syna.memory.models import MemoryItem
from syna.memory.schemas import (
    PageVerify,
    RedoRequest,
    SummaryConfirm,
    SummaryOut,
    SummarySourcesUpdate,
)
from syna.messaging import previews
from syna.pages import (
    document,
    duplicate,
    locking,
    privacy,
    project_home,
    reading,
    realtime,
    references,
    revisions,
    service,
    verification,
    visits,
    writing,
)
from syna.pages.models import DOCUMENT_KINDS, Page, PageKind, PageRevision
from syna.pages.move_history import MoveHistory
from syna.pages.realtime import rooms
from syna.pages.schemas import (
    LinkPreviewRequest,
    PageBacklink,
    PageContent,
    PageContentUpdate,
    PageCreate,
    PageDisplayOverrides,
    PageDuplicate,
    PageDuplicated,
    PageLevelChange,
    PageLevelUpdate,
    PageLinkPreviewOut,
    PageLock,
    PageMove,
    PageMoved,
    PageNode,
    PageOut,
    PageOwner,
    PageOwnerUpdate,
    PagePrivacy,
    PagePrivacyChange,
    PagePrivacyPreview,
    PageReferences,
    PageRevisionBlockRestore,
    PageRevisionComparison,
    PageRevisionCreate,
    PageRevisionDetail,
    PageRevisionOut,
    PageSkipped,
    PageUpdate,
    ReferenceCandidate,
    RevisionChangeAuthor,
    TrashedPage,
    TreeNode,
)
from syna.pages.service import PageAccess
from syna.permissions import (
    Principal,
    ProjectAccess,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)
from syna.ratelimit import RateLimiter
from syna.storage.router import _reject_oversized_body
from syna.whiteboards import cards
from syna.workspaces.models import Role, Workspace
from syna.workspaces.settings import get_settings as workspace_settings

router = APIRouter(tags=["pages"])

# Pages of the web a person has the server read for cards in pages.
link_previews = RateLimiter(limit=30, window=60.0)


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
AsProjectAdmin = Annotated[ProjectAccess, Depends(require_project_role(Role.ADMIN))]
Readable = Annotated[PageAccess, Depends(_page())]
Editable = Annotated[PageAccess, Depends(_page(Role.EDITOR, in_trash=False))]
Trashed = Annotated[PageAccess, Depends(_page(Role.EDITOR, in_trash=True))]
Purgeable = Annotated[PageAccess, Depends(_page(Role.ADMIN, in_trash=True))]


def _require_doc(found: PageAccess) -> None:
    if found.page.kind not in DOCUMENT_KINDS:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only the content of a doc page or a row can be replaced over HTTP",
        )


# --- Tree -------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/page-display-overrides")
async def list_page_display_overrides(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    project_id: uuid.UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageDisplayOverrides:
    """Count and list only live pages the caller can open that set a display override."""
    return await service.display_overrides(
        session, principal, access.workspace_id, project_id, offset=offset, limit=limit
    )


@router.get("/projects/{project_id}/pages", dependencies=ONLY_READS)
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
        private=payload.private,
        icon=payload.icon,
        parent_id=payload.parent_id,
        level_rank=payload.level_rank,
    )
    await session.commit()
    return await service.page_out(session, principal, page.id)


@router.get("/projects/{project_id}/private-pages")
async def my_private_pages(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> list[PageOut]:
    ids = await session.scalars(
        service.visible_pages(principal, project_id=access.project_id)
        .with_only_columns(Page.id)
        .join(Audience, Audience.id == Page.audience_id)
        .where(Audience.page_owner_id == principal.user_id, Page.trashed_at.is_(None))
        .order_by(Page.title, Page.id)
    )
    return [await service.page_out(session, principal, page_id) for page_id in ids]


@router.get("/pages/{page_id}/privacy")
async def page_privacy(found: Readable, session: SessionDep) -> PagePrivacy:
    return await privacy.details(session, found)


@router.put("/pages/{page_id}/privacy", responses=errors.responses(409, 422))
async def change_privacy(
    found: Editable, payload: PagePrivacyChange, session: SessionDep
) -> PagePrivacyPreview:
    preview = await privacy.change(session, found, payload)
    await session.commit()
    return preview


@router.get("/pages/{page_id}", dependencies=ONLY_READS)
async def get_page(found: Readable, principal: PrincipalDep, session: SessionDep) -> PageOut:
    return await service.page_out(session, principal, found.page.id)


@router.get("/pages/{page_id}/eligible-owners")
async def list_page_owners(found: Editable, session: SessionDep) -> list[PageOwner]:
    return await verification.eligible_owners(session, found)


@router.put("/pages/{page_id}/owner", responses=errors.responses(403, 404, 409, 422))
async def assign_page_owner(
    payload: PageOwnerUpdate, principal: SessionPrincipalDep, found: Editable, session: SessionDep
) -> PageOut:
    """Assign a page owner from a browser session as an editor."""
    await verification.set_owner(session, found, payload.owner_id)
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


@router.post("/pages/{page_id}/verification", responses=errors.responses(403, 404, 409))
async def verify_page(
    principal: SessionPrincipalDep,
    found: Readable,
    session: SessionDep,
    payload: PageVerify | None = None,
) -> PageOut:
    """Verify a page from a browser session as its owner or an editor."""
    if verification.can_verify(found) and found.page.trashed_at is None:
        await rooms.flush(found.page.id)
    await verification.verify(
        session, found, summary_revision=payload.summary_revision if payload else None
    )
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


async def _summary(session: SessionDep, principal: Principal, page_id: uuid.UUID) -> SummaryOut:
    """The page as a summary, read in one snapshot under the caller's access as it is then:
    after a write, access may have changed since it was checked, or the credential revoked."""
    await derivations.snapshot(session)
    if not await still_valid(session, principal):
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated")
    await service.get_page(session, principal, page_id)
    mirror_id = (await derivations.mirror_ids(session, [page_id])).get(page_id)
    if mirror_id is None:
        return SummaryOut.of(None, None)
    return SummaryOut.of(mirror_id, await derivations.summary(session, principal, mirror_id))


async def _mirror(session: SessionDep, principal: Principal, found: PageAccess) -> MemoryItem:
    """The page's mirror, locked; the caller's right to edit the page is checked again once
    the lock is held, so that a change of access made while it waited is seen. The page row
    is held too: a text stored meanwhile is either seen or waits for the caller."""
    await session.execute(
        select(Page.id).where(Page.id == found.page.id).with_for_update(read=True)
    )
    mirror = await derivations.page_mirror(session, found.page.id)
    if mirror is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "page.not_indexed",
            "This page is not in the memory yet: try again in a minute.",
        )
    await service.get_page(session, principal, found.page.id, Role.EDITOR, in_trash=False)
    return mirror


@router.get("/pages/{page_id}/summary")
async def get_page_summary(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """The page as a summary: the items it was derived from that the caller reads, whether
    someone asked for a redo, and whether a source changed after it was written."""
    return await _summary(session, principal, found.page.id)


@router.put("/pages/{page_id}/summary/sources", responses=errors.responses(404, 409, 422))
async def set_page_summary_sources(
    payload: SummarySourcesUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """Set the items the page was derived from (memory item ids of its workspace that the
    caller reads). A new link takes the source as it is now: when it changes later, the page
    is possibly stale until it is rewritten or a person confirms it. With `revision`, refused
    (409) when the summary changed since it was read."""
    mirror = await _mirror(session, principal, found)
    await derivations.set_sources(
        session,
        principal,
        mirror,
        payload.source_ids,
        agent=principal.token_id is not None,
        revision=payload.revision,
    )
    await session.commit()
    return await _summary(session, principal, found.page.id)


@router.post("/pages/{page_id}/summary/redo", responses=errors.responses(409))
async def request_page_redo(
    payload: RedoRequest, found: Editable, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """Flag the page as needing a redo. Every reader sees the flag; it is cleared when the
    page is rewritten or a person confirms it."""
    mirror = await _mirror(session, principal, found)
    derivations.request_redo(mirror, principal, payload.note, agent=principal.token_id is not None)
    await session.commit()
    return await _summary(session, principal, found.page.id)


@router.post("/pages/{page_id}/summary/confirm", responses=errors.responses(403, 409))
async def confirm_page_summary(
    payload: SummaryConfirm, principal: SessionPrincipalDep, found: Editable, session: SessionDep
) -> SummaryOut:
    """Confirm the page still holds against its sources as they are now (a person, from a
    browser session): the redo request and the possibly stale flag are cleared. Refused
    (409) when it changed since the person was shown `revision`."""
    mirror = await _mirror(session, principal, found)
    await derivations.confirm(session, mirror, principal=principal, revision=payload.revision)
    await session.commit()
    return await _summary(session, principal, found.page.id)


@router.post("/pages/{page_id}/link-preview", responses=errors.responses(403, 404, 429))
async def preview_link(
    payload: LinkPreviewRequest,
    principal: SessionPrincipalDep,
    found: Editable,
    session: SessionDep,
) -> PageLinkPreviewOut:
    """The title, description and a small picture of a page of the web, for its card in this
    page. Nothing is read when the workspace turned link previews off."""
    wait = link_previews.hit(str(principal.user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "page.preview_rate_limited",
            "Too many links in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    workspace = await session.get_one(Workspace, found.page.workspace_id)
    if not workspace_settings(workspace).link_previews:
        return PageLinkPreviewOut()
    return PageLinkPreviewOut(**(await previews.card_of(payload.url.strip()) or {}))


@router.get("/pages/{page_id}/children")
async def list_page_children(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> list[TreeNode]:
    """Children the caller can open, in order: sub-pages (``node`` ``page``) and the
    whiteboards nested under the page (``node`` ``whiteboard``, always leaves).
    Others are left out without a trace."""
    return await service.list_children(
        session,
        principal,
        project_id=found.page.project_id,
        parent_id=found.page.id,
        whiteboards=True,
    )


@router.post("/pages/{page_id}/visits", status_code=status.HTTP_204_NO_CONTENT)
async def record_page_visit(found: Readable, session: SessionDep) -> None:
    """The caller opened the page. Coming back within half an hour is the same visit."""
    await visits.record(session, found.page.id, found.access.user_id)
    await session.commit()


@router.get("/pages/{page_id}/visits")
async def list_page_visits(found: Editable, session: SessionDep) -> visits.PageVisitsOut:
    """Who opened the page and when, for the people who can edit it."""
    return await visits.summary(session, found.page.id)


@router.put("/pages/{page_id}/lock", responses=errors.responses(409))
async def lock_page(
    payload: PageLock, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Lock a finished doc or HTML page, or unlock it. While it is locked nobody changes its
    title, look or content (`page.locked`), agents included; any editor can unlock it."""
    await locking.set_locked(session, found, payload.locked)
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


@router.patch("/pages/{page_id}", responses=errors.responses(409))
async def update_page(
    payload: PageUpdate, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Rename the page, change its icon, whether it uses the full width of the window, whether
    it shows its sub-pages and its backlinks under the text, or its cover: a built-in colour
    (`cover.token`), a new position for its image (`cover.offset`), or none (`cover` null).
    Only a doc page or a database row has a cover (`page.cover_unsupported` otherwise); an
    image is uploaded with `POST /pages/{page_id}/cover`."""
    await service.update_page(session, found, payload.model_dump(exclude_unset=True))
    await session.commit()
    return await service.page_out(session, principal, found.page.id)


@router.post(
    "/pages/{page_id}/cover",
    dependencies=[Depends(_reject_oversized_body)],
    responses=errors.responses(409, 413),
)
async def upload_page_cover(
    file: UploadFile, found: Editable, principal: PrincipalDep, session: SessionDep
) -> PageOut:
    """Make an uploaded PNG, JPEG, GIF or WebP image the cover of a doc page or a database row.

    The image is stored with the attachments of the project, at the level of the page: it
    is served to the readers of the page only, follows it into the trash and out of it, to
    another project and to another level, and is deleted with it or when the cover is
    replaced or removed. Position it with `PATCH /pages/{page_id}` (`cover.offset`).
    """
    await service.set_cover_image(
        session, found, file, file_name=file.filename, content_type=file.content_type
    )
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


@router.post("/pages/{page_id}/move", responses=errors.responses(409))
async def move_page(
    payload: PageMove,
    found: Editable,
    principal: PrincipalDep,
    session: SessionDep,
    replay_ids: change_history.ReplayIds = None,
) -> PageMoved:
    """Move the page with its subtree, or reorder it among its siblings.

    The target is in the same workspace; another project needs the editor role
    there too. Under a more confidential parent the page is raised to its level.
    A move to another project whose readers would gain access to the page or its
    sub-pages (``move_change``, by role and clearance, without names) is
    previewed with ``dry_run`` and needs ``confirm_widening`` and a browser
    session: without it the answer is 409 ``page.widening_confirmation_required``
    with the preview in ``params.move_change``. Moving within a project, or to
    one whose readers already read it, needs nothing more.
    """
    page_id = found.page.id
    history = (
        MoveHistory(
            principal,
            page_id,
            "page",
            payload.undo_token,
            change_history.Replay(session, principal.user_id, replay_ids),
        )
        if not payload.dry_run and (payload.remember or payload.undo_token is not None)
        else None
    )
    affected, change, site_offline = await service.move_page(
        session,
        principal,
        found,
        project_id=payload.project_id,
        parent_id=payload.parent_id,
        before_id=payload.before_id,
        dry_run=payload.dry_run,
        confirm_widening=payload.confirm_widening,
        confirm_site_offline=payload.confirm_site_offline,
        history=history,
    )
    if payload.dry_run:
        await session.rollback()
    else:
        await session.commit()
        rooms.recheck(affected)
    out = await service.page_out(session, principal, page_id)
    return PageMoved(
        **out.model_dump(),
        applied=not payload.dry_run,
        move_change=change,
        site_offline=site_offline,
        undo_token=history.token if history else None,
        undo_replay=history.replay_id if history else None,
    )


@router.post(
    "/pages/{page_id}/duplicate",
    status_code=status.HTTP_201_CREATED,
    responses=errors.responses(409),
)
async def duplicate_page(
    found: Editable,
    principal: PrincipalDep,
    session: SessionDep,
    payload: PageDuplicate = PageDuplicate(),  # noqa: B008
) -> PageDuplicated:
    """Copy a document, database, or HTML page next to the original, titled "Copy of ...".

    The copy is in the same parent, project and level, right after the original, and has its
    content, icon, width and cover; its history starts empty. Citations, mentions, embedded
    whiteboards and files keep their ids, so each reader sees in the copy what they see in the
    original. Needs the editor role.

    `include_subpages` also copies document pages, HTML pages, databases, and their rows under
    it. Refused with 403 when it holds a page the caller cannot open, and with 409
    `page.duplicate_too_large` beyond 200 pages. A database is copied (schema, views and
    templates) only when none of its properties leads to another database; otherwise it is
    listed in `skipped`, and duplicating it directly is refused with 409
    `page.not_duplicable`. Whiteboards under a page are not copied and are listed too.
    """
    done = await duplicate.duplicate_page(
        session, principal, found, include_subpages=payload.include_subpages
    )
    await session.commit()
    out = await service.page_out(session, principal, done.page.id)
    return PageDuplicated(
        **out.model_dump(),
        copied_pages=done.pages,
        copied_rows=done.rows,
        skipped=[
            PageSkipped(id=item.id, kind=item.kind, reason=item.reason) for item in done.skipped
        ],
    )


# --- The home of a project ---------------------------------------------------


@router.get("/projects/{project_id}/home")
async def get_project_home(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> project_home.ProjectHome:
    """The page the project opens on, when one is chosen and the caller can read it."""
    return await project_home.get(session, principal, access)


@router.put("/projects/{project_id}/home", responses=errors.responses(403, 404, 409))
async def choose_project_home(
    payload: project_home.ProjectHome,
    access: AsProjectAdmin,
    principal: PrincipalDep,
    session: SessionDep,
) -> project_home.ProjectHome:
    """Open the project on one of its pages, or on its overview again with null."""
    home = await project_home.choose(session, principal, access, payload.page_id)
    await session.commit()
    return home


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


async def _content(session: SessionDep, found: service.PageAccess) -> PageContent:
    readable = await session.scalar(
        service.visible_pages(found.principal)
        .with_only_columns(Page.id)
        .where(Page.id == found.page.id)
    )
    if readable is None:
        raise ApiError(404, "page.not_found", "Page not found")
    body = await reading.content(session, found.page.id)
    snapshot = await references.visible_snapshot(
        session, found.principal, found.page.workspace_id, body.snapshot
    )
    return PageContent(
        version=body.version,
        text=body.text,
        content=snapshot,
        snapshot_only=body.snapshot_only,
    )


@router.get("/pages/{page_id}/content")
async def get_page_content(found: Readable, session: SessionDep) -> PageContent:
    """The content as stored, including what connected editors typed until now."""
    await rooms.flush(found.page.id)
    return await _content(session, found)


@router.get("/pages/{page_id}/writing", responses=errors.responses(404, 409))
async def get_page_writing(found: Readable, session: SessionDep) -> writing.WritingAvailability:
    return await writing.availability(session, found)


@router.post(
    "/pages/{page_id}/writing",
    responses={**errors.responses(403, 404, 409), 502: {"model": errors.ErrorResponse}},
)
async def rewrite_page(
    payload: writing.WritingRequest, found: Editable, session: SessionDep
) -> writing.RewriteProposal:
    return await writing.rewrite(session, found, payload)


@router.post(
    "/pages/{page_id}/question",
    responses={**errors.responses(403, 404, 409), 502: {"model": errors.ErrorResponse}},
)
async def ask_about_page(
    payload: writing.PageQuestion, found: Readable, session: SessionDep
) -> writing.PageAnswer:
    return await writing.ask(session, found, payload)


@router.post(
    "/pages/{page_id}/writing/check",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=errors.responses(403, 404, 409),
)
async def check_page_writing(
    payload: writing.WritingContext, found: Editable, session: SessionDep
) -> None:
    await writing.check_context(session, found, payload, editing=True)


@router.put("/pages/{page_id}/content", responses=errors.responses(409))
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
            agent_revision=session.info.get(service.AgentRevision),
        )
    except realtime.VersionConflict as conflict:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The page changed since version {payload.base_version}: it is now at version "
            f"{conflict.version}. Read it again before writing.",
        ) from conflict
    except realtime.DocumentTooLarge as too_large:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"The page would be too large: {too_large}"
        ) from too_large
    except realtime.PageGone as gone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found") from gone
    return await _content(session, found)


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
    if found.page.kind in DOCUMENT_KINDS:
        text, content = document.derive(revisions.without_generated(revision.state))
        content = await references.visible_snapshot(
            session, found.principal, found.page.workspace_id, content
        )
    return PageRevisionDetail(
        **service.revision_out(revision, created_by_name, restored_from_shown).model_dump(),
        text=text,
        content=content,
        html=html_document.decode(revision.state) if found.page.kind is PageKind.HTML else None,
    )


@router.get("/pages/{page_id}/revision-comparison")
async def compare_page_revisions(
    found: Readable,
    session: SessionDep,
    from_revision_id: uuid.UUID,
    to_revision_id: uuid.UUID | None = None,
) -> PageRevisionComparison:
    """Compare two readable revisions, or one revision and the current document."""
    _require_doc(found)
    source, _, _ = await service.get_revision(
        session, found.principal, found.page.id, from_revision_id
    )
    reverse = False
    current_version = None
    can_restore = False
    if to_revision_id is None:
        await rooms.flush(found.page.id)
        current = await service.current_revision_state(session, found)
        state, version, title = current.state, current.version, current.title
        author = RevisionChangeAuthor(name=current.name, agent=None, at=current.updated_at)
        current_version = version
        can_restore = (
            found.access.role.at_least(Role.EDITOR)
            and found.page.trashed_at is None
            and source.level_rank <= current.level_rank
            and version > source.page_version
        )
    else:
        target, _, _ = await service.get_revision(
            session, found.principal, found.page.id, to_revision_id
        )
        title = target.title
        reverse = source.page_version > target.page_version
        if reverse:
            source, target = target, source
        state, version = target.state, target.page_version
        author = RevisionChangeAuthor(name=None, agent=None, at=target.created_at)
    # The extra checkpoint detects when the attribution budget would be exceeded.
    history = await service.revision_checkpoints(
        session, found, source.page_version, version, limit=revisions.MAX_COMPARISON_CHECKPOINTS + 1
    )
    rows = await asyncio.to_thread(
        revisions.compare,
        source.state,
        state,
        old_version=source.page_version,
        new_version=version,
        history=history,
        final_author=author,
        reverse=reverse,
        can_restore=can_restore,
    )
    return PageRevisionComparison(title=title, rows=rows, current_version=current_version)


@router.post(
    "/pages/{page_id}/revisions/{revision_id}/restore-block", status_code=status.HTTP_204_NO_CONTENT
)
async def restore_page_revision_block(
    revision_id: uuid.UUID, payload: PageRevisionBlockRestore, found: Editable
) -> None:
    """Restore a block as a new version of the current document."""
    _require_doc(found)

    def restore(doc: Doc, source: PageRevision) -> None:
        if payload.base_version > source.page_version and revisions.restore(
            doc, source.state, payload.block_id
        ):
            return
        raise errors.ApiError(
            409, "page.revision_block_unchanged", "This content is already current."
        )

    try:
        await rooms.restore(
            found,
            revision_id,
            restore,
            base_version=payload.base_version,
        )
    except realtime.VersionConflict as conflict:
        raise errors.ApiError(
            409, "page.revision_stale", "The page changed. Refresh the comparison and try again."
        ) from conflict
    except realtime.DocumentTooLarge as too_large:
        raise errors.ApiError(
            413, "request.too_large", "The page would be too large."
        ) from too_large
    except realtime.PageGone as gone:
        raise errors.ApiError(404, "page.not_found", "Page not found.") from gone


@router.post(
    "/pages/{page_id}/revisions/{revision_id}/restore",
    status_code=status.HTTP_201_CREATED,
    responses=errors.responses(409),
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
    if found.page.kind is PageKind.HTML:
        revision, _, _ = await service.get_revision(
            session, found.principal, found.page.id, revision_id
        )
        changed = []
        if revision.level_rank > found.page.level_rank:
            _, changed = await service.change_level(
                session,
                found.principal,
                found,
                revision.level_rank,
                confirm_lowering=False,
                dry_run=False,
            )
        version = await html_pages.write(session, found, "", restore_id=revision_id)
        restored = await service.get_restore_revision(
            session, found.principal, found.page.id, version
        )
        await session.commit()
        rooms.recheck(changed)
        return service.revision_out(*restored)

    _require_doc(found)
    revision, _, _ = await service.get_revision(
        session, found.principal, found.page.id, revision_id
    )
    level_rank = revision.level_rank
    if level_rank > found.page.level_rank:
        await reading.require_writable(session, found.page.id)
        _, changed = await service.change_level(
            session, found.principal, found, level_rank, confirm_lowering=False, dry_run=False
        )
        await session.commit()
        rooms.recheck(changed)

    def restore(doc: Doc, source: PageRevision) -> None:
        revisions.restore_document(doc, source.state)

    try:
        version = await rooms.restore(found, revision_id, restore)
    except realtime.DocumentTooLarge as too_large:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"The page would be too large: {too_large}"
        ) from too_large
    except realtime.PageGone as gone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found") from gone
    return service.revision_out(
        *await service.get_restore_revision(session, found.principal, found.page.id, version)
    )


# --- References -------------------------------------------------------------


def _backlink(page: Page) -> PageBacklink:
    return PageBacklink(
        id=page.id,
        project_id=page.project_id,
        kind=page.kind,
        title=page.title,
        icon=page.icon,
        level_rank=page.level_rank,
        updated_at=page.updated_at,
    )


@router.get("/pages/{page_id}/references")
async def get_page_references(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> PageReferences:
    """What the page cites and links to, as the caller may see it.

    A cited item the caller cannot read is a placeholder without title or
    excerpt, and so is a page they cannot open. Editors of the page also get
    how many of the page's readers can read each cited item. References follow
    the content with a delay of a few seconds.
    """
    return await references.resolve(session, principal, found)


@router.get("/pages/{page_id}/backlinks")
async def list_page_backlinks(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> list[PageBacklink]:
    """The pages that link to this one and the whiteboards that show it as a card, among the
    ones the caller can open, most recently changed first."""
    pages = await references.backlinks_of(session, principal, found.page)
    boards = await cards.boards_showing(session, principal, found.page)
    return sorted(
        [*(_backlink(page) for page in pages), *(cards.backlink(board) for board in boards)],
        key=lambda backlink: backlink.updated_at,
        reverse=True,
    )


@router.get("/memory/items/{item_id}/backlinks")
async def list_memory_item_backlinks(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> list[PageBacklink]:
    """The pages that cite a memory item and that the caller can open."""
    item = await get_readable(session, principal, item_id)
    return [_backlink(page) for page in await references.backlinks_of(session, principal, item)]


@router.get("/references/lookup")
async def lookup_reference_targets(
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200, description="Part of a title.")],
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=25)] = 10,
) -> list[ReferenceCandidate]:
    """Memory items and pages whose title contains the text, to insert a citation or a mention.

    Only what the caller can read, titles starting with the text first. Without
    `workspace_id` or `project_id` it spans every workspace of the caller.
    """
    return await references.lookup(
        session, principal, q, workspace_id=workspace_id, project_id=project_id, limit=limit
    )


# --- Realtime ---------------------------------------------------------------


@router.websocket("/realtime/pages/{page_id}")
async def collaborate_on_page(websocket: WebSocket, page_id: uuid.UUID) -> None:
    """Yjs sync and awareness for one page, as spoken by the ``y-websocket`` provider."""
    await realtime.serve(websocket, page_id)
