"""Public links: managing the link of a page, the workspace listing and the public reader."""

import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.databases.models import Database
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.instance import settings as instance_settings
from syna.memory import derivations
from syna.pages import service as pages
from syna.pages.models import PageKind
from syna.pages.service import PageAccess
from syna.permissions import Duty, Principal, Role, WorkspaceAccess, require_duty
from syna.sharing import content, service
from syna.sharing.limits import public_limiter
from syna.sharing.models import PublicLink
from syna.sharing.schemas import (
    PublicAppearance,
    PublicCover,
    PublicLinkCreate,
    PublicLinkPreview,
    PublicLinkPreviewRequest,
    PublicLinkState,
    PublicLinkUpdate,
    PublicPage,
    PublicPageNode,
    WorkspacePublicLink,
)
from syna.sites.schemas import SiteNode, SiteRowDetail, SiteView, SiteViewDefinition
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.download import MEDIA_TYPES, byte_range, first_bytes
from syna.storage.models import Attachment
from syna.storage.router import INLINE_TYPES
from syna.storage.service import DEFAULT_CONTENT_TYPE

router = APIRouter(tags=["public links"])


# --- The link of a page -----------------------------------------------------


def _page(minimum: Role = Role.VIEWER) -> Callable[..., Awaitable[PageAccess]]:
    async def dependency(
        page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> PageAccess:
        return await pages.get_page(session, principal, page_id, minimum)

    return dependency


async def _publishable(
    page_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> PageAccess:
    """A page to publish: widening the audience needs a browser session, never a token."""
    return await pages.get_page(session, principal, page_id)


Readable = Annotated[PageAccess, Depends(_page())]
Publishable = Annotated[PageAccess, Depends(_publishable)]


async def _state(session: AsyncSession, principal: Principal, found: PageAccess) -> PublicLinkState:
    state = await service.share_state(session, found.page.id)
    # Like creating a link, managing it needs a browser session.
    manager = principal.token_id is None and await service.can_manage(session, found)
    return PublicLinkState(
        page_id=found.page.id,
        published=state.published,
        published_via_page_id=state.via_page_id,
        link=await service.link_info(session, found.principal, state.link, manager=manager)
        if state.link
        else None,
        can_manage=manager,
    )


@router.get("/pages/{page_id}/public-link")
async def get_public_link(
    found: Readable, principal: PrincipalDep, session: SessionDep
) -> PublicLinkState:
    """Whether the page is public. Every reader of the page may know it; only who can
    manage the link gets its address."""
    return await _state(session, principal, found)


@router.post("/pages/{page_id}/public-link/preview", responses=responses(403, 404, 409))
async def preview_public_link(
    payload: PublicLinkPreviewRequest, found: Publishable, session: SessionDep
) -> PublicLinkPreview:
    """Exactly what confirming a link would make public now: show it before creating,
    resuming or turning sub-pages on, and send its ``page_ids`` and ``attachment_ids`` back
    with the confirmation. With a link, also what it does not serve yet."""
    link = await service.live_link(session, found.page.id)
    return await service.preview(
        session, found, include_subpages=payload.include_subpages, link=link
    )


@router.post(
    "/pages/{page_id}/public-link",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 409, 422),
)
async def create_public_link(
    payload: PublicLinkCreate,
    found: Publishable,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> PublicLinkState:
    """Publish the page read-only to anyone with the link.

    Requires ``confirm: true`` after showing the preview, with the preview's
    ``page_ids``, ``attachment_ids``, ``level_rank`` and ``project_id``: 409
    ``public_link.preview_stale`` (fresh preview in ``params.preview``) when
    confirming would publish anything else now. Allowed by the workspace setting
    ``public_links`` to admins or editors of the project.
    """
    await service.create_link(
        session,
        found,
        include_subpages=payload.include_subpages,
        expires_at=payload.expires_at,
        confirm=payload.confirm,
        scope=payload,
    )
    await session.commit()
    return await _state(session, principal, found)


@router.patch("/pages/{page_id}/public-link", responses=responses(403, 404, 409, 422))
async def update_public_link(
    payload: PublicLinkUpdate,
    found: Publishable,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> PublicLinkState:
    """Change or confirm again the link. Including sub-pages, extending or removing the expiry
    and resuming need ``confirm: true``; resuming also publishes what is pending."""
    # The project first, then the link: the order of the changes that suspend links.
    found = await service.lock_page(session, found)
    link = await service.live_link(session, found.page.id, lock=True)
    if link is None:
        raise service.not_found()
    changes = {
        name: getattr(payload, name)
        for name in ("include_subpages", "expires_at")
        if name in payload.model_fields_set
    }
    if changes.get("include_subpages", False) is None:
        del changes["include_subpages"]
    await service.update_link(
        session,
        found,
        link,
        changes,
        resume=payload.resume,
        confirm=payload.confirm,
        scope=payload,
    )
    await session.commit()
    return await _state(session, principal, found)


@router.delete(
    "/pages/{page_id}/public-link",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def revoke_public_link(
    found: Annotated[PageAccess, Depends(_page(Role.EDITOR))], session: SessionDep
) -> None:
    """End the link for good. Any editor of the page may take it offline."""
    link = await service.live_link(session, found.page.id, lock=True)
    if link is None:
        raise service.not_found()
    await service.revoke(session, link)
    await session.commit()


# --- Administration ---------------------------------------------------------

LooksAfterSecurity = Annotated[WorkspaceAccess, Depends(require_duty(Duty.SECURITY))]


@router.get("/workspaces/{workspace_id}/public-links")
async def list_workspace_public_links(
    access: LooksAfterSecurity, principal: PrincipalDep, session: SessionDep
) -> list[WorkspacePublicLink]:
    """The links of the workspace that are not revoked, with who created it and when.

    Only links of pages the caller can open (project and level) are listed.
    """
    return await service.workspace_links(session, principal, access.workspace_id)


@router.delete(
    "/workspaces/{workspace_id}/public-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def revoke_workspace_public_link(
    link_id: uuid.UUID, access: LooksAfterSecurity, principal: PrincipalDep, session: SessionDep
) -> None:
    """Revoke a link of the workspace listing: only of a page the caller can open."""
    link = await session.scalar(
        service.manageable_links(principal, access.workspace_id)
        .where(PublicLink.id == link_id)
        .with_for_update(of=PublicLink)
    )
    if link is None:
        raise service.not_found()
    await service.revoke(session, link)
    await session.commit()


# --- The public reader --------------------------------------------------------
# No session, no cookie. Every failure is the same 404, whatever the reason.

PUBLIC_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    # A revoked link must not survive in a cache.
    "Cache-Control": "no-store",
    # The token is in the address: never send it to another site.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def _gone() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "public_link.not_found",
        "This link does not exist or is no longer available",
        headers=PUBLIC_HEADERS,
    )


async def _public(request: Request, response: Response) -> None:
    response.headers.update(PUBLIC_HEADERS)
    wait = public_limiter.hit(request.client.host if request.client else "unknown")
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "public_link.throttled",
            "Too many requests",
            params={"retry_after": wait},
            headers={**PUBLIC_HEADERS, "Retry-After": str(wait)},
        )


Public = Depends(_public)


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise _gone() from None


def _cover(shown: dict | None) -> PublicCover | None:
    return PublicCover(**shown) if shown is not None else None


async def public_snapshot[T](session: AsyncSession, read: Callable[[], Awaitable[T]]) -> T:
    """Read and settle a publication in one snapshot, retrying concurrent settlements."""
    for attempt in range(1, 4):
        try:
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            result = await read()
            await session.commit()
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "40001" or attempt == 3:
                raise
            await session.rollback()
        else:
            return result


@dataclass(frozen=True, slots=True)
class Reading:
    """A publication being read: through a public link, or by a person it was shared with
    (``syna.grants``)."""

    publication: content.Publication
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    attachment_path: content.AttachmentPath
    # Whether databases show their values: not on a link confirmed before they did.
    database_values: bool
    workspace_name: str | None
    # Whether cells name the people in them: only for who already sees them in the workspace.
    names_people: bool = False


def _reading(opened: service.Opened, token: str) -> Reading:
    return Reading(
        publication=opened.publication,
        workspace_id=opened.link.workspace_id,
        project_id=opened.link.project_id,
        attachment_path=content.public_attachment_path(token),
        database_values=opened.link.database_values,
        workspace_name=opened.workspace_name,
    )


def _database_scope(reading: Reading):
    """What database views may show: the publication itself. Its pages (rows not served are
    not listed, and nothing outside is named or linked), its project and level."""
    # The site modules import this router: load them only when they are needed.
    from syna.sites import databases

    publication = reading.publication
    return databases.Scope(
        project_id=reading.project_id,
        level_rank=publication.ceiling,
        nodes={
            shared.id: SiteNode(
                id=shared.id,
                parent_id=None if shared.id == publication.root.id else shared.parent_id,
                title=shared.title,
                icon=None,
                kind=shared.kind.value,
            )
            for shared in publication.shown
        },
        slug=None,
        confirmed_views=None,
        rows_of=publication.rows_of,
        names_people=reading.names_people,
    )


@dataclass(frozen=True, slots=True)
class _DatabaseParts:
    description: str | None = None
    views: list[SiteViewDefinition] | None = None
    view: SiteView | None = None
    row: SiteRowDetail | None = None


async def _database_parts(
    session: AsyncSession, reading: Reading, page: content.SharedPage
) -> _DatabaseParts:
    """The description and first view of a database, or the properties of a row, as a site
    shows them; nothing for a link confirmed before databases showed their values."""
    if page.kind not in (PageKind.DATABASE, PageKind.ROW) or not reading.database_values:
        return _DatabaseParts()
    from syna.sites import databases

    scope = _database_scope(reading)
    if page.kind == PageKind.DATABASE:
        description = await session.scalar(
            select(Database.description).where(Database.id == page.id)
        )
        views, first = await databases.one_view(session, scope, page.id, None)
        return _DatabaseParts(description=description or None, views=views, view=first)
    parent = scope.nodes[page.id].parent_id
    if parent is None:
        return _DatabaseParts()
    return _DatabaseParts(row=await databases.row_detail(session, scope, page.id, parent))


async def leave_out_unseen(session: AsyncSession, reading: Reading) -> None:
    """Takes out of a publication the rows no view of it shows."""
    from syna.sites import databases

    reading.publication.unseen = await databases.unseen(session, _database_scope(reading))


async def _open(session: AsyncSession, token: str) -> service.Opened | None:
    """The link of a token, without the rows no view of it shows."""
    opened = await service.open_link(session, token)
    if opened is not None:
        await leave_out_unseen(session, _reading(opened, token))
    return opened


async def _read_snapshot(
    session: AsyncSession, token: str, page_id: str | None
) -> tuple[PublicPage, uuid.UUID] | None:
    opened = await _open(session, token)
    if opened is None:
        return None
    wanted = opened.publication.root.id if page_id is None else _uuid(page_id)
    shown = await read_page(session, _reading(opened, token), wanted)
    return (shown, opened.link.id) if shown is not None else None


async def read_view(
    session: AsyncSession, reading: Reading, page_id: uuid.UUID, view_id: uuid.UUID
) -> SiteView | None:
    """A view of a database of the publication, with the rows it serves."""
    from syna.sites import databases

    if not reading.database_values or not any(
        page.id == page_id and page.kind == PageKind.DATABASE for page in reading.publication.pages
    ):
        return None
    _, shown = await databases.one_view(session, _database_scope(reading), page_id, view_id)
    return shown


async def read_page(
    session: AsyncSession, reading: Reading, page_id: uuid.UUID
) -> PublicPage | None:
    """A page of the publication, made safe for its reader; None when it is not in it."""
    publication = reading.publication
    page = next((page for page in publication.shown if page.id == page_id), None)
    if page is None:
        return None
    rendered = await content.render(
        session,
        publication,
        {page.id},
        attachment_path=reading.attachment_path,
        workspace_id=reading.workspace_id,
        project_id=reading.project_id,
        include_charts=True,
    )
    parts = await _database_parts(session, reading, page)
    look = await instance_settings.get_settings(session)
    needs_redo, possibly_stale = await derivations.page_flags(session, page.id)
    return PublicPage(
        id=page.id,
        title=page.title,
        kind=page.kind,
        needs_redo=needs_redo,
        possibly_stale=possibly_stale,
        full_width=page.full_width,
        show_subpages=page.show_subpages,
        content=rendered.get(page.id),
        chart=publication.charts.get(page.id),
        description=parts.description,
        views=parts.views,
        view=parts.view,
        row=parts.row,
        cover=_cover(content.public_cover(page, reading.attachment_path, publication.attachments)),
        workspace_name=reading.workspace_name,
        appearance=PublicAppearance(palette=look.palette, font_pair=look.font_pair),
        pages=[
            PublicPageNode(
                id=shared.id,
                parent_id=None if shared.id == publication.root.id else shared.parent_id,
                title=shared.title,
                kind=shared.kind,
            )
            for shared in publication.shown
        ],
        truncated=publication.truncated,
    )


async def _read(session: AsyncSession, token: str, page_id: str | None) -> PublicPage:
    result = await public_snapshot(session, lambda: _read_snapshot(session, token, page_id))
    if result is None:
        raise _gone()
    shown, link_id = result
    # Counting simultaneous reads must not force them to rerender their snapshots.
    await service.record_view(session, link_id)
    await session.commit()
    return shown


@router.get("/public/shares/{token}", dependencies=[Public], responses=responses(404, 429))
async def read_public_page(token: str, session: SessionDep) -> PublicPage:
    """The page a public link publishes, as stored (no realtime), with nothing beyond it."""
    return await _read(session, token, None)


@router.get(
    "/public/shares/{token}/pages/{page_id}",
    dependencies=[Public],
    responses=responses(404, 429),
)
async def read_public_subpage(token: str, page_id: str, session: SessionDep) -> PublicPage:
    """A sub-page of a link that includes them."""
    return await _read(session, token, page_id)


@router.get(
    "/public/shares/{token}/pages/{page_id}/views/{view_id}",
    dependencies=[Public],
    responses=responses(404, 429),
)
async def read_public_database_view(
    token: str, page_id: str, view_id: str, session: SessionDep
) -> SiteView:
    """Another view of a database of the link (its `views`), with the rows the link serves."""

    async def read() -> SiteView | None:
        opened = await _open(session, token)
        if opened is None:
            return None
        return await read_view(session, _reading(opened, token), _uuid(page_id), _uuid(view_id))

    shown = await public_snapshot(session, read)
    if shown is None:
        raise _gone()
    return shown


def _disposition(file_name: str, inline: bool) -> str:
    fallback = file_name.encode("ascii", "ignore").decode().replace('"', "") or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


@router.get(
    "/public/shares/{token}/attachments/{attachment_id}",
    dependencies=[Public],
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}, **responses(404, 429)},
)
async def download_public_attachment(
    token: str, attachment_id: str, session: SessionDep, request: Request
) -> StreamingResponse:
    """A file shown in a page of the link; no other file is reachable this way."""

    async def read() -> Attachment | None:
        opened = await _open(session, token)
        if opened is None:
            return None
        wanted = _uuid(attachment_id)
        if not await service.served_attachment(session, opened, wanted):
            return None
        return await session.get(Attachment, wanted)

    attachment = await public_snapshot(session, read)
    if attachment is None:
        raise _gone()
    return await stream_public_attachment(attachment, _gone, request.headers.get("range"))


async def stream_public_attachment(
    attachment: Attachment, missing: Callable[[], ApiError], wanted: str | None = None
) -> StreamingResponse:
    """``wanted`` is the ``Range`` header of the request (see syna.storage.download)."""
    size = attachment.size_bytes
    part = byte_range(wanted, size)
    try:
        chunks = await get_storage().open(attachment.storage_key, part[0] if part else 0)
    except BlobNotFound:
        raise missing() from None
    inline = attachment.content_type in INLINE_TYPES
    typed = inline or attachment.content_type in MEDIA_TYPES
    length = part[1] - part[0] + 1 if part else size
    return StreamingResponse(
        first_bytes(chunks, length) if part else chunks,
        status_code=status.HTTP_206_PARTIAL_CONTENT if part else status.HTTP_200_OK,
        media_type=attachment.content_type if typed else DEFAULT_CONTENT_TYPE,
        headers={
            **PUBLIC_HEADERS,
            **({"Content-Range": f"bytes {part[0]}-{part[1]}/{size}"} if part else {}),
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Disposition": _disposition(attachment.file_name, inline),
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


# --- Logs -------------------------------------------------------------------

_TOKEN_IN_PATH = re.compile(r"(/public/(?:shares|forms|calendar)/)[^/?#\s]+")


class RedactShareTokens(logging.Filter):
    """Keeps tokens of public links out of the access log of the server."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_IN_PATH.sub(r"\1<token>", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        elif isinstance(record.msg, str):
            record.msg = _TOKEN_IN_PATH.sub(r"\1<token>", record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(RedactShareTokens())
