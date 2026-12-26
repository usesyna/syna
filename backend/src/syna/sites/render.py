"""Sanitized page and whiteboard content. Reference labels come from the live site tree."""

import json
import re
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator
from functools import lru_cache
from typing import Any
from urllib.parse import unquote, urlsplit

from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import weblinks
from syna.config import get_settings
from syna.pages import document
from syna.pages.models import Page
from syna.sharing import content
from syna.sites.schemas import SiteBoardElement, SiteNode
from syna.sites.scope import OpenSite
from syna.whiteboards import document as board_document
from syna.whiteboards.models import Whiteboard, WhiteboardImage

_SHORT = re.compile(r"^/(?:pages|whiteboards)/([^/]+)/?$")
_SCENE_FIELDS = frozenset(
    {
        "id",
        "type",
        "x",
        "y",
        "width",
        "height",
        "angle",
        "strokeColor",
        "backgroundColor",
        "fillStyle",
        "strokeWidth",
        "strokeStyle",
        "roughness",
        "opacity",
        "seed",
        "version",
        "versionNonce",
        "index",
        "groupIds",
        "frameId",
        "roundness",
        "boundElements",
        "updated",
        "locked",
        "points",
        "pressures",
        "simulatePressure",
        "lastCommittedPoint",
        "startBinding",
        "endBinding",
        "startArrowhead",
        "endArrowhead",
        "elbowed",
        "fixedSegments",
        "startIsSpecial",
        "endIsSpecial",
        "text",
        "originalText",
        "fontSize",
        "fontFamily",
        "textAlign",
        "verticalAlign",
        "containerId",
        "autoResize",
        "lineHeight",
        "name",
        "fileId",
        "status",
        "scale",
        "crop",
    }
)
_SHAPES = frozenset(
    {
        "rectangle",
        "ellipse",
        "diamond",
        "line",
        "arrow",
        "freedraw",
        "text",
        "frame",
        "magicframe",
        "image",
    }
)


def attachment_path(slug: str, item_id: uuid.UUID) -> str:
    return f"/api/v1/public/sites/{slug}/attachments/{item_id}"


def _id(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def url_target(value: Any, slug: str | None, allowed: Collection[uuid.UUID]) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    base = urlsplit(get_settings().public_base_url)
    if parts.netloc and parts.netloc != base.netloc:
        return None
    if parts.scheme and parts.scheme != base.scheme:
        return None
    path = unquote(parts.path)
    if short := _SHORT.fullmatch(path):
        target = _id(short[1])
    elif slug is not None and path.startswith(f"/s/{slug}/"):
        target = _id(path.removeprefix(f"/s/{slug}/"))
    elif reference := weblinks.reference(path):
        target = reference[1] if reference[0] in ("page", "whiteboard") else None
    else:
        target = None
    return target if target in allowed else None


def _sanitize(
    snapshot: dict,
    slug: str,
    pages: frozenset,
    boards: frozenset,
    html_pages: frozenset,
    databases: tuple,
    files: frozenset,
) -> dict | None:
    allowed = set(pages | boards)
    return content.sanitize(
        snapshot,
        attachment_path=lambda item: attachment_path(slug, item),
        pages=allowed,
        attachments=set(files),
        names={},
        site=content.SiteReferences(
            target=lambda value: url_target(value, slug, allowed),
            attachment_path=lambda item: attachment_path(slug, item),
            boards=set(boards),
            html_pages=html_pages,
            databases=dict(databases),
        ),
    )


@lru_cache(maxsize=128)
def _cached_document(serialized: str, slug: str, refs: tuple) -> dict | None:
    # The caller rechecks the live grant and supplies only the currently reachable references.
    return _sanitize(json.loads(serialized), slug, *refs)


def page_document(
    snapshot: dict | None,
    slug: str,
    nodes: dict[uuid.UUID, SiteNode],
    files: set[uuid.UUID],
    views: dict[str, dict[str, list[str]]],
) -> dict | None:
    if not snapshot:
        return None
    # The cache key includes only references used by this document.
    refs = set()
    for node in document.nodes(snapshot):
        attrs = node.get("attrs") or {}
        refs.update(
            filter(
                None,
                (
                    _id(attrs.get(key))
                    for key in (
                        "pageId",
                        "whiteboardId",
                        "databaseId",
                        document.HTML_PAGE_ATTRIBUTE,
                    )
                ),
            )
        )
        if target := url_target(attrs.get("href"), slug, nodes.keys()):
            refs.add(target)
        for mark in node.get("marks") or []:
            if (
                isinstance(mark, dict)
                and isinstance(mark.get("attrs"), dict)
                and (target := url_target(mark["attrs"].get("href"), slug, nodes.keys()))
            ):
                refs.add(target)
    public = refs & nodes.keys()
    boards = frozenset(key for key in public if nodes[key].kind == "whiteboard")
    databases = tuple(
        (key, frozenset(filter(None, map(_id, views.get(str(key), {})))))
        for key in sorted(public)
        if nodes[key].kind == "database"
    )
    html_pages = frozenset(key for key in public if nodes[key].kind == "html")
    scope = (frozenset(public) - boards, boards, html_pages, databases, frozenset(files))
    serialized = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    if len(serialized) <= 65_536:
        return _cached_document(serialized, slug, scope)
    return _sanitize(snapshot, slug, *scope)


def _shown_elements(snapshot: dict | None) -> Iterator[dict]:
    elements = [
        element for element in (snapshot or {}).get("elements", []) if isinstance(element, dict)
    ]
    restricted = {
        element["id"]
        for element in elements
        if isinstance(element.get("id"), str)
        and (element.get("link") or element.get("type") in ("iframe", "embeddable"))
    }
    children = defaultdict(set)
    for element in elements:
        if isinstance(element.get("id"), str):
            for key in ("containerId", "frameId"):
                if isinstance(parent := element.get(key), str):
                    children[parent].add(element["id"])
    hidden = set()
    pending = list(restricted)
    while pending:
        descendants = children[pending.pop()] - hidden
        hidden.update(descendants)
        pending.extend(descendants)
    for element in elements:
        if not element.get("isDeleted") and element.get("id") not in hidden:
            yield element


def _board_files(snapshot: dict | None, elements: Iterable[dict]) -> dict[str, uuid.UUID]:
    used = {
        element.get("fileId")
        for element in elements
        if element.get("type") == "image" and not element.get("link")
    }
    return {
        key: item
        for key, ref in (snapshot or {}).get("files", {}).items()
        if key in used and isinstance(ref, dict) and (item := _id(ref.get("attachmentId")))
    }


def board_files(snapshot: dict | None) -> dict[str, uuid.UUID]:
    return _board_files(snapshot, _shown_elements(snapshot))


def board_elements(
    snapshot: dict | None, slug: str, allowed: set[uuid.UUID], files: set[uuid.UUID]
) -> list[SiteBoardElement]:
    elements = list(_shown_elements(snapshot))
    images = _board_files(snapshot, elements)
    result = []
    for element in elements:
        kind = element.get("type")
        card = board_document.card_of(element)
        link = element.get("link")
        target = card.id if card and card.id in allowed else url_target(link, slug, allowed)
        file_id = images.get(element.get("fileId"))
        attachment = (
            attachment_path(slug, file_id) if kind == "image" and file_id in files else None
        )
        if kind in ("embeddable", "iframe") or link or (kind == "image" and not attachment):
            geometry = {
                key: element[key]
                for key in ("x", "y", "width", "height", "angle")
                if key in element
            }
            result.append(
                SiteBoardElement(shape=geometry, target=target, placeholder=target is None)
            )
        elif kind in _SHAPES:
            shape = {key: value for key, value in element.items() if key in _SCENE_FIELDS}
            result.append(SiteBoardElement(shape=shape, attachment=attachment))
    return result


async def page_snapshots(session: AsyncSession, ids: set[uuid.UUID]) -> dict:
    if not ids:
        return {}
    rows = await session.execute(select(Page.id, Page.content_json).where(Page.id.in_(ids)))
    return {row.id: row.content_json for row in rows}


async def board_snapshots(session: AsyncSession, ids: set[uuid.UUID]) -> dict:
    if not ids:
        return {}
    rows = await session.execute(
        select(Whiteboard.id, Whiteboard.content_json).where(Whiteboard.id.in_(ids))
    )
    return {row.id: row.content_json for row in rows}


def _attachment_refs(snapshot: dict | None) -> set[uuid.UUID]:
    refs = set()
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        kind = node.get("type")
        children = node.get("content") or []
        if kind not in content.NODE_TYPES and kind != "link":
            continue
        if any(
            isinstance(child, dict) and child.get("type") == content.LIVING_BLOCK
            for child in children
        ):
            continue
        attrs = node.get("attrs") or {}
        if kind in ("image", "video", "audio", "file", "link"):
            ref = content.site_attachment_id(attrs.get("href" if kind == "link" else "url"))
            if ref is not None:
                refs.add(ref)
            continue
        if kind == "text":
            for mark in node.get("marks") or []:
                if isinstance(mark, dict) and mark.get("type") == "link":
                    raw = mark.get("attrs")
                    ref = (
                        content.site_attachment_id(raw.get("href"))
                        if isinstance(raw, dict)
                        else None
                    )
                    if ref is not None:
                        refs.add(ref)
                    break
        pending.extend(children)
    return refs


async def attachments(
    session: AsyncSession,
    opened: OpenSite,
    pages: dict,
    boards: dict,
    *,
    board_attachments: Callable[[uuid.UUID], Awaitable[set[uuid.UUID]]] | None = None,
) -> set[uuid.UUID]:
    refs = set().union(*(_attachment_refs(snapshot) for snapshot in pages.values()))
    pairs = {
        (board, ref) for board, snapshot in boards.items() for ref in board_files(snapshot).values()
    }
    if pairs or refs:
        owned = await session.execute(
            select(WhiteboardImage.whiteboard_id, WhiteboardImage.attachment_id).where(
                WhiteboardImage.attachment_id.in_(refs | {ref for _, ref in pairs}),
            )
        )
        owners = owned.all()
        missing = {
            board
            for board, ref in owners
            if ref in refs and board in opened.entries and board not in boards
        }
        for board in missing:
            if board_attachments is None:
                snapshot = (await board_snapshots(session, {board})).get(board)
                files = set(board_files(snapshot).values())
            else:
                files = await board_attachments(board)
            pairs.update((board, ref) for ref in refs & files)
        for board, ref in owners:
            if board in opened.entries and (board, ref) in pairs:
                refs.add(ref)
            else:
                refs.discard(ref)
    return await eligible_attachments(session, opened, refs)


async def eligible_attachments(
    session: AsyncSession, opened: OpenSite, refs: set[uuid.UUID]
) -> set[uuid.UUID]:
    if opened.confirmed_files is not None:
        refs = {key for key in refs if str(key) in opened.confirmed_files}
    if not refs:
        return set()
    blocked_covers = await session.scalars(
        select(Page.cover_attachment_id).where(
            Page.cover_attachment_id.in_(refs), Page.id.not_in(opened.entries)
        )
    )
    return await content.qualifying_attachments(
        session,
        refs.difference(blocked_covers),
        workspace_id=opened.workspace_id,
        project_id=opened.site.project_id,
        ceiling=opened.site.level_rank,
    )


async def has_attachment(session: AsyncSession, opened: OpenSite, attachment_id: uuid.UUID) -> bool:
    if not await eligible_attachments(session, opened, {attachment_id}):
        return False
    board = await session.scalar(
        select(WhiteboardImage.whiteboard_id).where(WhiteboardImage.attachment_id == attachment_id)
    )
    if board is not None:
        if board not in opened.entries:
            return False
        snapshot = (await board_snapshots(session, {board})).get(board)
        return attachment_id in board_files(snapshot).values()

    # Filter in PostgreSQL before fetching any JSON. Normalize dashes and the
    # JSON escapes for whitespace removed by the URL parser. The exact check
    # below still requires a live reference in a rendered block.
    searchable = func.replace(
        func.regexp_replace(cast(Page.content_json, Text), r"\\[nrt]", "", "g"), "-", ""
    )
    pages = (key for key, entry in opened.entries.items() if entry.node.kind != "whiteboard")
    candidates = await session.stream_scalars(
        select(Page.content_json).where(
            Page.id.in_(pages), searchable.ilike(f"%{attachment_id.hex}%")
        ),
        execution_options={"yield_per": 1},
    )
    try:
        async for snapshot in candidates:
            if attachment_id in _attachment_refs(snapshot):
                return True
    finally:
        await candidates.close()
    return False
