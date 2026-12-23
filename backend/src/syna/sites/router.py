import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.files.extract import html_to_text
from syna.html_pages import document as html_document
from syna.memory import derivations
from syna.pages import document
from syna.pages.display import inherited_value
from syna.pages.models import Page, PageRevision
from syna.permissions import ProjectAccess, SessionPrincipalDep, require_project_role
from syna.sharing.router import PUBLIC_HEADERS, Public, public_snapshot, stream_public_attachment
from syna.sites import databases, render, scope, service
from syna.sites.models import PublicSite
from syna.sites.schemas import (
    SiteConfirmation,
    SiteItem,
    SitePreview,
    SiteRead,
    SiteSearchResult,
    SiteSettings,
    SiteState,
)
from syna.storage.models import Attachment
from syna.workspaces.models import Project, Role, Workspace

router = APIRouter(tags=["sites"])
Editor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]


@router.get("/projects/{project_id}/site", responses=responses(404))
async def get_project_site(
    access: Editor, principal: SessionPrincipalDep, session: SessionDep
) -> SiteState:
    return await service.state(session, access)


@router.post("/projects/{project_id}/site/preview", responses=responses(403, 404, 409, 422))
async def preview_project_site(
    payload: SiteSettings,
    access: Editor,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SitePreview:
    return await service.preview(session, principal, access, payload)


@router.put("/projects/{project_id}/site", responses=responses(403, 404, 409, 422))
async def publish_project_site(
    payload: SiteConfirmation,
    access: Editor,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SiteState:
    return await service.publish(session, principal, access, payload)


@router.delete("/projects/{project_id}/site", responses=responses(403, 404))
async def unpublish_project_site(
    access: Editor,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SiteState:
    return await service.unpublish(session, principal, access)


async def _page_content(
    session: AsyncSession,
    opened: scope.OpenSite,
    key: uuid.UUID,
    board_attachments: Callable[[uuid.UUID], Awaitable[set[uuid.UUID]]] | None = None,
) -> dict | None:
    pages = await render.page_snapshots(session, {key})
    allowed = await render.attachments(
        session, opened, pages, {}, board_attachments=board_attachments
    )
    return render.page_document(
        pages.get(key), opened.site.slug, opened.nodes, allowed, opened.site.confirmed["views"]
    )


async def _item(session: AsyncSession, opened: scope.OpenSite, key: uuid.UUID) -> SiteItem:
    entry = opened.entries.get(key)
    if entry is None:
        raise scope.not_found()
    slug = opened.site.slug
    if entry.node.kind == "whiteboard":
        boards = await render.board_snapshots(session, {key})
        allowed = await render.attachments(session, opened, {}, boards)
        return SiteItem(
            id=key,
            board=render.board_elements(boards.get(key), slug, opened.entries.keys(), allowed),
        )
    # Whether the page may be outdated, which every reader sees.
    needs_redo, possibly_stale = await derivations.page_flags(session, key)
    flags = {"needs_redo": needs_redo, "possibly_stale": possibly_stale}
    if entry.node.kind == "html":
        return SiteItem(
            id=key,
            **flags,
            full_width=True,
            html_revision=opened.site.confirmed["html"][str(key)]["version"],
        )
    full_width = await session.scalar(
        select(func.coalesce(Page.full_width, inherited_value("full_width")))
        .select_from(Page)
        .join(Project, Project.id == Page.project_id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Page.id == key, Project.id == opened.site.project_id)
    )
    if entry.node.kind == "database":
        views = await databases.views_for(session, databases.site_scope(opened), {key})
        return SiteItem(id=key, **flags, full_width=full_width, views=views.get(key, []))
    parent = entry.node.parent_id
    row = (
        await databases.row_detail(session, databases.site_scope(opened), key, parent)
        if entry.node.kind == "row" and parent is not None
        else None
    )
    return SiteItem(
        id=key,
        **flags,
        full_width=full_width,
        content=await _page_content(session, opened, key),
        row=row,
    )


@router.get("/public/sites/{slug}", dependencies=[Public], responses=responses(404, 429))
async def get_public_site(
    slug: str,
    session: SessionDep,
    item: uuid.UUID | None = None,
) -> SiteRead:
    async def read() -> SiteRead:
        opened = await scope.open_site(session, slug)
        selected = item or opened.site.root_id
        return SiteRead(
            title=opened.site.title,
            icon=opened.site.icon,
            theme=opened.site.theme,
            root_id=opened.site.root_id,
            nodes=list(opened.nodes.values()),
            item=await _item(session, opened, selected) if selected else None,
        )

    return await public_snapshot(session, read)


@router.get(
    "/public/sites/{slug}/items/{item_id}", dependencies=[Public], responses=responses(404, 429)
)
async def get_public_site_item(slug: str, item_id: uuid.UUID, session: SessionDep) -> SiteItem:
    async def read() -> SiteItem:
        return await _item(session, await scope.open_site(session, slug), item_id)

    return await public_snapshot(session, read)


async def _confirmed_html(session: AsyncSession, opened: scope.OpenSite, key: uuid.UUID) -> str:
    entry = opened.entries.get(key)
    if entry is None or entry.node.kind != "html":
        raise scope.not_found()
    confirmed = opened.site.confirmed["html"][str(key)]
    state = await session.scalar(
        select(PageRevision.state).where(
            PageRevision.id == uuid.UUID(confirmed["id"]),
            PageRevision.page_id == key,
            PageRevision.page_version == confirmed["version"],
            PageRevision.level_rank <= opened.site.level_rank,
        )
    )
    if state is None:
        raise scope.not_found()
    return html_document.decode(state)


@router.get(
    html_document.PUBLIC_PATH,
    # The document is HTML; its errors are JSON like every other.
    response_class=Response,
    dependencies=[Public],
    responses={
        200: {"content": {"text/html": {"schema": {"type": "string"}}}},
        **responses(404, 429),
    },
)
async def get_public_html_page_document(
    slug: str, item_id: uuid.UUID, session: SessionDep
) -> HTMLResponse:
    async def read() -> str:
        return await _confirmed_html(session, await scope.open_site(session, slug), item_id)

    return HTMLResponse(await public_snapshot(session, read))


class SearchBoards:
    def __init__(self, session: AsyncSession, opened: scope.OpenSite, needle: str) -> None:
        self.session = session
        self.opened = opened
        self.needle = needle
        # Keep the eligible attachment IDs and one short excerpt per board.
        self.results: dict[uuid.UUID, tuple[set[uuid.UUID], str | None]] = {}

    async def _lines(
        self, key: uuid.UUID, snapshot: dict | None, files: set[uuid.UUID]
    ) -> AsyncIterator[str]:
        yield self.opened.nodes[key].title
        for element in render.board_elements(
            snapshot, self.opened.site.slug, self.opened.entries.keys(), files
        ):
            for attr in ("text", "name"):
                if isinstance(text := element.shape.get(attr), str):
                    yield text

    async def read(self, key: uuid.UUID) -> tuple[set[uuid.UUID], str | None]:
        if key not in self.results:
            boards = await render.board_snapshots(self.session, {key})
            files = await render.attachments(self.session, self.opened, {}, boards)
            async with aclosing(self._lines(key, boards.get(key), files)) as lines:
                excerpt = await _search_excerpt(lines, self.needle)
            self.results[key] = files, excerpt
        return self.results[key]

    async def attachments(self, key: uuid.UUID) -> set[uuid.UUID]:
        files, _ = await self.read(key)
        return files


async def _search_lines(
    cells: databases.Cells, boards: SearchBoards, key: uuid.UUID
) -> AsyncIterator[str]:
    opened = boards.opened
    node = opened.nodes[key]
    yield node.title
    if node.kind == "html":
        text = html_to_text(await _confirmed_html(cells.session, opened, key))
        if text:
            yield text
        return
    doc = await _page_content(cells.session, opened, key, boards.attachments)
    for item in document.nodes(doc):
        if item.get("type") in ("text", "siteFileLink") and isinstance(item.get("text"), str):
            yield item["text"]
    if node.kind == "database":
        async with aclosing(databases.search_text(cells, key)) as lines:
            async for line in lines:
                yield line


async def _search_excerpt(lines: AsyncIterator[str], needle: str) -> str | None:
    # Keep the context for a match across adjacent lines and cut off once
    # the first excerpt is complete, even if there are more views or rows.
    window = ""
    end = None
    async for line in lines:
        window = f"{window} {line}" if window else line
        if end is None:
            offset = window.casefold().find(needle)
            if offset < 0:
                window = window[-(55 + len(needle)) :]
                continue
            window = window[max(0, offset - 55) :]
            end = min(offset, 55) + len(needle) + 85
        if len(window) >= end:
            return window[:end]
    return window if end is not None else None


@router.get("/public/sites/{slug}/search", dependencies=[Public], responses=responses(404, 429))
async def search_public_site(
    slug: str,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> list[SiteSearchResult]:
    async def read() -> list[SiteSearchResult]:
        opened = await scope.open_site(session, slug)
        needle = q.strip().casefold()
        if not needle:
            return []
        boards = SearchBoards(session, opened, needle)
        cells = databases.Cells(session, databases.site_scope(opened), for_search=True)
        results = []
        for key, node in opened.nodes.items():
            if node.kind == "whiteboard":
                _, excerpt = await boards.read(key)
            else:
                async with aclosing(_search_lines(cells, boards, key)) as lines:
                    excerpt = await _search_excerpt(lines, needle)
            if excerpt is not None:
                results.append(SiteSearchResult(id=key, title=node.title, excerpt=excerpt))
            if len(results) == 30:
                break
        return results

    return await public_snapshot(session, read)


@router.get(
    "/public/sites/{slug}/attachments/{attachment_id}",
    dependencies=[Public],
    response_class=StreamingResponse,
    responses=responses(404, 429),
)
async def get_public_site_attachment(
    slug: str,
    attachment_id: uuid.UUID,
    session: SessionDep,
    request: Request,
) -> StreamingResponse:
    async def read() -> Attachment:
        opened = await scope.open_site(session, slug)
        if not await render.has_attachment(session, opened, attachment_id):
            raise scope.not_found()
        attachment = await session.get(Attachment, attachment_id)
        if attachment is None:
            raise scope.not_found()
        return attachment

    attachment = await public_snapshot(session, read)
    return await stream_public_attachment(attachment, scope.not_found, request.headers.get("range"))


@router.post(
    "/public/sites/{slug}/visits",
    dependencies=[Public],
    status_code=204,
    responses=responses(404, 429),
)
async def record_public_site_visit(slug: str, session: SessionDep) -> Response:
    opened = await scope.open_site(session, slug)
    # No cookie or visitor identity is stored. A simultaneous revocation wins.
    await session.execute(
        update(PublicSite)
        .where(PublicSite.id == opened.site.id, PublicSite.published_at == opened.site.published_at)
        .values(visits=PublicSite.visits + 1)
    )
    await session.commit()
    return Response(status_code=204, headers=PUBLIC_HEADERS)


@router.get("/public/sites/check/s/{path:path}", include_in_schema=False)
async def check_public_site_path(path: str, request: Request, session: SessionDep) -> Response:
    """The web server checks the grant before serving the reader's app shell."""
    slug, _, item = path.strip("/").partition("/")

    async def read() -> None:
        if not slug:
            raise scope.not_found()
        opened = await scope.open_site(session, slug)
        if item:
            try:
                key = uuid.UUID(item)
            except ValueError:
                raise scope.not_found() from None
            if key not in opened.entries:
                raise scope.not_found()

    try:
        await public_snapshot(session, read)
    except ApiError as error:
        if error.status_code != 404:
            raise
        return _unavailable(request)
    return Response(status_code=204, headers=PUBLIC_HEADERS)


def _unavailable(request: Request) -> HTMLResponse:
    language = "it" if request.headers.get("accept-language", "").lower().startswith("it") else "en"
    message = {
        "en": "This site or page is unavailable.",
        "it": "Il sito o la pagina non è disponibile.",
    }[language]
    return HTMLResponse(
        f"""<!doctype html><html lang="{language}">
        <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
        <meta name="color-scheme" content="light dark">
        <title>{message}</title><main><h1>{message}</h1></main></html>""",
        status_code=404,
        headers=PUBLIC_HEADERS,
    )
