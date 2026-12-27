"""What a public link shows: the pages it covers and their content made safe for anyone.

One function, :func:`publication`, decides it for both the preview shown before
a link is created and the public endpoints, so the preview always says exactly
what is served.

* The pages: the shared page, and with sub-pages its descendants that are not
  in the trash, are in the same project and are not above the level of the
  shared page as it is now. For a link, only those that were confirmed: a page
  created or moved under the shared page later is not served until someone
  confirms the link again. A sub-page is reached only through its parent, so a
  page that is not served hides its subtree.
* The content (:func:`sanitize`), from the stored JSON snapshot: memory
  citations and mentions of pages outside the link are omitted. A mention of a person
  becomes the person's name as plain text only when that name is already written in the page outside
  its living blocks, otherwise
  a placeholder, and never carries the person's id; comment anchors are
  removed; attachments keep a link (through the token) only when they qualify,
  otherwise their address is emptied. Only the node types and marks of the
  editor (:data:`NODE_TYPES`, :data:`MARK_TYPES`) go through: anything else is
  dropped with its content, an unknown mark is dropped from its text. A living
  block is left out with everything it holds: it is derived from memory that
  the page's signed-in readers can open, never for anonymous readers. An
  embedded whiteboard or database is left out with its block. A synced block becomes
  a placeholder without an id (``siteEmbed`` with no attributes), on a link as on a site,
  and the blocks nested under it stay: its content is never served. A saved chart
  of a database in the publication can use the rows the same link serves.
  The list of child pages goes through as an empty block: the reader
  shows in its place the sub-pages the link serves (the pages of the publication), never
  a title from the document. A callout keeps its text, its tone (note, decision or
  warning), and its icon and colour when they are known ones, no other attribute.
  Columns keep their layout and are made safe like the rest:
  a column left with nothing (it held only blocks that are left out or
  emptied) is dropped, a column list left without columns too, and a width
  that is not a positive number is removed. A link or
  a media address goes through only with an ``http``, ``https`` or ``mailto``
  scheme (a link mark keeps nothing but its ``href``); any other address is
  emptied and a link without a safe address keeps only its text.
* The attachments: those referenced by the pages above, and the images of their covers,
  in the trash of nobody, in the same project and not above the level of the shared page; for
  a link, only those that were confirmed. Any other file keeps its block with
  an empty address, whatever the reason, so the reader cannot tell why.
"""

import math
import re
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import permissions
from syna.auth.models import User
from syna.config import get_settings
from syna.databases import charts, query
from syna.databases.access import Reader, open_to
from syna.databases.models import Database, DatabaseView, DatabaseViewLayout
from syna.pages import dates, dependencies, document
from syna.pages.display import inherited_value
from syna.pages.document import attachment_ids
from syna.pages.markdown import CALLOUT, callout_attrs
from syna.pages.models import Page, PageKind
from syna.sharing.models import PublicLink, PublicLinkStatus
from syna.storage.models import Attachment
from syna.workspaces.models import Action, Project, Workspace

# A link never serves more pages than this.
MAX_PAGES = 500

CITATION_PLACEHOLDER = "citationPlaceholder"
MENTION_PLACEHOLDER = "mentionPlaceholder"
PERSON_PLACEHOLDER = "personPlaceholder"
PLACEHOLDERS = (CITATION_PLACEHOLDER, MENTION_PLACEHOLDER, PERSON_PLACEHOLDER)

# The block an automation rule keeps up to date (see "Living blocks" in syna.pages.document).
LIVING_BLOCK = "livingBlock"
PUBLIC_CHART = "publicDatabaseChart"

# What the public reader may receive: the nodes and marks of the editor.
NODE_TYPES = frozenset(
    {
        "doc",
        "blockGroup",
        "blockContainer",
        document.COLUMN_LIST,
        document.COLUMN,
        document.CHILD_PAGES_BLOCK,
        "paragraph",
        "heading",
        "quote",
        "bulletListItem",
        "numberedListItem",
        "checkListItem",
        "toggleListItem",
        CALLOUT,
        "codeBlock",
        "divider",
        "pageBreak",
        "table",
        "tableRow",
        "tableHeader",
        "tableCell",
        "tableParagraph",
        "image",
        "video",
        "audio",
        "file",
        "tableOfContents",
        "math",
        "embed",
        "bookmark",
        "button",
        "tabs",
        "tab",
        "text",
        "hardBreak",
        document.PAGE_MENTION,
        document.DATE_MENTION,
    }
)
MARK_TYPES = frozenset(
    {"bold", "italic", "underline", "strike", "code", "link", "textColor", "backgroundColor"}
)
# Attributes read as addresses, and the schemes they may use.
_URL_ATTRIBUTES = frozenset({"url", "href", "src"})
_SAFE_SCHEMES = frozenset({"http", "https", "mailto"})
# Browsers ignore these in a scheme: "java\tscript:" is "javascript:".
_IGNORED_IN_URLS = re.compile(r"[\x00-\x20\x7f]")

type Json = dict[str, Any]


# The address a reader downloads an attachment from.
AttachmentPath = Callable[[uuid.UUID], str]


def public_attachment_path(token: str) -> AttachmentPath:
    return lambda attachment_id: f"/api/v1/public/shares/{token}/attachments/{attachment_id}"


@dataclass(frozen=True, slots=True)
class SharedPage:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    title: str
    kind: PageKind
    position: int
    full_width: bool
    show_subpages: bool
    cover_attachment_id: uuid.UUID | None
    cover_token: str | None
    cover_offset: int
    has_inserted_answer: bool
    snapshot: Json | None
    level_rank: int


class PublicChart(BaseModel):
    title: str
    chart: charts.ChartResult


@dataclass(slots=True)
class Publication:
    """What a link makes public, as of now."""

    root: SharedPage
    # The root first, then the sub-pages in tree order.
    pages: list[SharedPage]
    ceiling: int
    attachments: set[uuid.UUID] = field(default_factory=set)
    charts: dict[uuid.UUID, PublicChart] = field(default_factory=dict)
    # The attachments confirmed for a link; None for a preview, which shows all.
    confirmed_attachments: frozenset[uuid.UUID] | None = None
    # The signed-in person it is for: the rows a row rule gives them are theirs to read.
    # None for a public link, which never holds a row of some people.
    rows_of: uuid.UUID | None = None
    # Whether pages were left out because there are more than a reader is served.
    truncated: bool = False
    # The rows of a public link that no view shows, with what is inside them
    # (``syna.sites.databases.unseen``): counted in charts, never named or opened.
    unseen: Collection[uuid.UUID] = frozenset()

    @property
    def page_ids(self) -> set[uuid.UUID]:
        return {page.id for page in self.pages}

    @property
    def shown(self) -> list[SharedPage]:
        return [page for page in self.pages if page.id not in self.unseen]


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def living_blocks(snapshot: Any) -> int:
    """How many living blocks a page holds: a public link leaves them out."""
    return sum(1 for node in document.nodes(snapshot) if node.get("type") == LIVING_BLOCK)


def embedded_whiteboards(snapshot: Any) -> int:
    """How many whiteboard blocks a page holds: a public link leaves them out."""
    return sum(
        1 for node in document.nodes(snapshot) if node.get("type") == document.WHITEBOARD_BLOCK
    )


def embedded_databases(snapshot: Any) -> int:
    """How many databases a page shows: a public link leaves them out."""
    return sum(
        1 for node in document.nodes(snapshot) if node.get("type") == document.DATABASE_VIEW_BLOCK
    )


def mentioned_users(snapshot: Any) -> set[uuid.UUID]:
    found = set()
    for node in document.nodes(snapshot):
        if node.get("type") == document.USER_MENTION:
            user_id = _uuid((node.get("attrs") or {}).get(document.USER_ATTRIBUTE))
            if user_id is not None:
                found.add(user_id)
    return found


# --- Sanitising -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SiteReferences:
    target: Callable[[Any], uuid.UUID | None]
    attachment_path: Callable[[uuid.UUID], str]
    boards: set[uuid.UUID]
    html_pages: frozenset[uuid.UUID]
    databases: dict[uuid.UUID, frozenset[uuid.UUID]]


_SITE_ATTRS = frozenset(
    {
        "level",
        "checked",
        "language",
        "tone",
        "width",
        "colspan",
        "rowspan",
        "colwidth",
        "textAlignment",
        "textColor",
        "backgroundColor",
        "showPreview",
        "previewWidth",
    }
)

# What a public reader receives of the blocks that show the web or a formula.
_WEB_ATTRS = {
    "math": ("expression",),
    "tab": ("title",),
    "button": ("label", "url"),
    "embed": ("url", "height"),
    "bookmark": ("url", "title", "description", "site"),
}


@dataclass(frozen=True, slots=True)
class _Context:
    attachment_path: AttachmentPath
    pages: set[uuid.UUID]
    attachments: set[uuid.UUID]
    names: dict[uuid.UUID, str]
    text: str
    charts: dict[tuple[uuid.UUID, uuid.UUID | None], PublicChart]
    site: SiteReferences | None


def sanitize(
    snapshot: Json | None,
    *,
    attachment_path: AttachmentPath,
    pages: set[uuid.UUID],
    attachments: set[uuid.UUID],
    names: dict[uuid.UUID, str],
    charts: dict[tuple[uuid.UUID, uuid.UUID | None], PublicChart] | None = None,
    site: SiteReferences | None = None,
) -> Json | None:
    """The snapshot of a page as the public may read it (see the module docstring)."""
    if not isinstance(snapshot, dict):
        return None
    context = _Context(
        attachment_path,
        pages,
        attachments,
        names,
        _written_text(snapshot).casefold(),
        charts or {},
        site,
    )
    return _node(snapshot, context)


def _written_text(node: Any) -> str:
    """The text of a snapshot without the blocks a public link leaves out: what people wrote."""
    if not isinstance(node, dict) or _holds_left_out_block(node):
        return ""
    if isinstance(node.get("text"), str):
        return node["text"]
    children = [child for child in node.get("content") or [] if isinstance(child, dict)]
    joiner = "" if any(child.get("type") == "text" for child in children) else "\n"
    return joiner.join(_written_text(child) for child in children)


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(parts: SplitResult, scheme: str) -> tuple[str, str, int | None]:
    """Scheme, host and effective port; raises ValueError for a port that is not one."""
    host = (parts.hostname or "").rstrip(".")
    port = parts.port
    return scheme, host, _DEFAULT_PORTS.get(scheme) if port is None else port


def on_site(value: Any) -> bool:
    """Whether a URL points at this instance: a relative one, or one on its origin, the
    default port written out or not."""
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value.strip())
        base = urlsplit(get_settings().public_base_url)
        base_scheme = base.scheme.lower()
        scheme = parts.scheme.lower() or base_scheme
        if not parts.netloc:
            return scheme == base_scheme
        return _origin(parts, scheme) == _origin(base, base_scheme)
    except ValueError:
        return False


def site_attachment_id(value: Any) -> uuid.UUID | None:
    if not on_site(value):
        return None
    match = document.ATTACHMENT_URL.fullmatch(urlsplit(value.strip()).path)
    return _uuid(match[1]) if match else None


def _attr(value: Any, context: _Context) -> Any:
    if context.site is not None:
        attachment = site_attachment_id(value)
        if attachment is not None:
            return (
                context.site.attachment_path(attachment)
                if attachment in context.attachments
                else ""
            )
        return value
    if not isinstance(value, str) or not document.ATTACHMENT_URL.search(value):
        return value
    ids = [_uuid(found) for found in document.ATTACHMENT_URL.findall(value)]
    if len(ids) == 1 and ids[0] in context.attachments:
        return context.attachment_path(ids[0])
    return ""


def _url(value: Any, context: _Context) -> str:
    """An address the public may follow, or "" (see the module docstring)."""
    if not isinstance(value, str):
        return ""
    rewritten = _attr(value, context)
    if rewritten != value:
        return rewritten
    try:
        parts = urlsplit(_IGNORED_IN_URLS.sub("", value))
    except ValueError:
        return ""
    if parts.scheme.lower() not in _SAFE_SCHEMES:
        return ""
    if parts.scheme.lower() != "mailto" and not parts.netloc:
        return ""
    return value.strip()


def _plain(value: Any) -> bool:
    scalar = (str, int, float, bool, type(None))
    return isinstance(value, scalar) or (
        isinstance(value, list) and all(isinstance(item, scalar) for item in value)
    )


def _attrs(attrs: Json, context: _Context) -> Json:
    return {
        key: _url(value, context) if key in _URL_ATTRIBUTES else _attr(value, context)
        for key, value in attrs.items()
        if _plain(value)
    }


def _mark(mark: Any, context: _Context) -> Json | None:
    if not isinstance(mark, dict) or mark.get("type") not in MARK_TYPES:
        return None
    attrs = mark.get("attrs") if isinstance(mark.get("attrs"), dict) else {}
    if mark["type"] == "link":
        href = _url(attrs.get("href"), context)
        return {"type": "link", "attrs": {"href": href}} if href else None
    result: Json = {"type": mark["type"]}
    if context.site is not None:
        attrs = (
            {"stringValue": attrs["stringValue"]}
            if isinstance(attrs.get("stringValue"), str)
            else {}
        )
    if attrs:
        result["attrs"] = _attrs(attrs, context)
    return result


def _site_mention(target: uuid.UUID | None) -> Json:
    if target is None:
        return {"type": MENTION_PLACEHOLDER}
    return {"type": document.PAGE_MENTION, "attrs": {"pageId": str(target)}}


def _site_reference(node: Json, attrs: Json, context: _Context) -> Json | None:
    site = context.site
    assert site is not None
    kind = node.get("type")
    if kind in (document.WHITEBOARD_BLOCK, document.DATABASE_VIEW_BLOCK):
        board = kind == document.WHITEBOARD_BLOCK
        target = _uuid(
            attrs.get(document.WHITEBOARD_ATTRIBUTE if board else document.DATABASE_ATTRIBUTE)
        )
        if target in (site.boards if board else site.databases):
            view = _uuid(attrs.get(document.VIEW_ATTRIBUTE)) if not board else None
            if view is not None and view not in site.databases[target]:
                return {"type": "siteEmbed"}
            return {
                "type": "siteEmbed",
                "attrs": {"pageId": str(target), "viewId": str(view) if view else None},
            }
        return {"type": "siteEmbed"}
    if kind == document.HTML_PAGE_BLOCK:
        target = _uuid(attrs.get(document.HTML_PAGE_ATTRIBUTE))
        if target not in site.html_pages:
            return None
        height = attrs.get(document.HTML_HEIGHT_ATTRIBUTE)
        return {
            "type": "siteEmbed",
            "attrs": {"pageId": str(target), "height": height if type(height) is int else None},
        }
    if kind in ("embed", "externalEmbed", "iframe", "bookmark", document.SYNCED_BLOCK):
        return {"type": "siteEmbed"}
    if kind == "whiteboardMention":
        target = _uuid(attrs.get(document.WHITEBOARD_ATTRIBUTE))
        return _site_mention(target if target in site.boards else None)
    if kind == "link":
        href = attrs.get("href")
        file = site_attachment_id(href)
        if file in context.attachments:
            return {"type": "siteFileLink", "attrs": {"href": site.attachment_path(file)}}
        return _site_mention(site.target(href))
    if kind == "text":
        for mark in node.get("marks") or []:
            if isinstance(mark, dict) and mark.get("type") == "link":
                raw = mark.get("attrs")
                href = raw.get("href") if isinstance(raw, dict) else None
                linked = _attr(href, context)
                if (
                    isinstance(linked, str)
                    and linked.startswith("/api/v1/public/sites/")
                    and linked != href
                ):
                    return {
                        "type": "siteFileLink",
                        "attrs": {"href": linked},
                        "text": node.get("text", ""),
                    }
                return _site_mention(site.target(href))
    if kind in ("image", "video", "audio", "file"):
        url = _attr(attrs.get("url"), context)
        if not isinstance(url, str) or url == attrs.get("url") or not url:
            return {"type": "siteEmbed"}
        return {
            "type": kind,
            "attrs": {
                "url": url,
                # The name of a published file is what its download already carries.
                **{
                    key: value
                    for key, value in attrs.items()
                    if (key in _SITE_ATTRS or key == "name") and _plain(value)
                },
            },
        }
    return None


def _node(node: Json, context: _Context) -> Json | None:
    node_type = node.get("type")
    attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
    original = attrs
    if context.site is not None and (reference := _site_reference(node, attrs, context)):
        return reference
    if node_type == document.MEMORY_CITATION:
        return {"type": CITATION_PLACEHOLDER} if context.site is not None else None
    if node_type == document.PAGE_MENTION:
        page_id = _uuid(attrs.get(document.MENTION_ATTRIBUTE))
        if page_id is not None and page_id in context.pages:
            return {"type": document.PAGE_MENTION, "attrs": {"pageId": str(page_id)}}
        return _site_mention(None) if context.site is not None else None
    if node_type == document.BUTTON and not str(attrs.get("url") or "").startswith("https://"):
        # What it does needs an account.
        return None
    if node_type == document.DATE_MENTION:
        # Without who is reminded.
        if dates.address({"date": attrs.get("date")}) is None:
            return None
        return {"type": document.DATE_MENTION, "attrs": {"date": attrs["date"]}}
    if node_type == document.USER_MENTION:
        name = context.names.get(_uuid(attrs.get(document.USER_ATTRIBUTE)))
        if name and name.casefold() in context.text:
            return {"type": "text", "text": name}
        return {"type": PERSON_PLACEHOLDER}
    if node_type == document.SYNCED_BLOCK:
        return {"type": "siteEmbed"}
    if node_type == document.DATABASE_VIEW_BLOCK:
        key = _chart_ref(node)
        chart = context.charts.get(key) if key is not None else None
        return {"type": PUBLIC_CHART, "attrs": chart.model_dump(mode="json")} if chart else None
    if context.site is not None:
        if node_type == LIVING_BLOCK or any(
            isinstance(child, dict) and child.get("type") == LIVING_BLOCK
            for child in node.get("content") or []
        ):
            return {"type": "blockContainer", "content": [{"type": "siteEmbed"}]}
        attrs = {key: value for key, value in attrs.items() if key in _SITE_ATTRS}
    elif _holds_left_out_block(node, context.charts):
        return None
    if node_type not in NODE_TYPES:
        return None
    result: Json = {"type": node_type}
    if node_type == "text":
        result["text"] = node.get("text") if isinstance(node.get("text"), str) else ""
    if node_type == CALLOUT:
        # Its tone, icon and colour, and nothing else.
        result["attrs"] = callout_attrs(original)
    elif node_type in _WEB_ATTRS:
        kept = {k: original.get(k) for k in _WEB_ATTRS[node_type]}
        result["attrs"] = _attrs({k: v for k, v in kept.items() if v is not None}, context)
    elif attrs:
        result["attrs"] = _attrs(attrs, context)
    marks = [kept for mark in node.get("marks") or [] if (kept := _mark(mark, context))]
    if marks:
        result["marks"] = marks
    content = node.get("content")
    if isinstance(content, list):
        children = [_node(child, context) for child in content if isinstance(child, dict)]
        kept = [child for child in children if child is not None]
        if kept:
            result["content"] = kept
    if node_type in (document.COLUMN_LIST, document.COLUMN):
        return _layout(result)
    return result


def _layout(node: Json) -> Json | None:
    """A column or a column list as the public may read it, or None when nothing is left in it.

    In a column, a container left empty (it held a block the public may not receive) is
    dropped too: it shows nothing and would keep an empty column open.
    """
    if node.get("type") == document.COLUMN:
        kept = [child for child in node.get("content") or [] if child.get("content")]
        if kept:
            node["content"] = kept
        else:
            node.pop("content", None)
    if not node.get("content"):
        return None
    width = (node.get("attrs") or {}).pop(document.COLUMN_WIDTH_ATTRIBUTE, None)
    if (
        isinstance(width, int | float)
        and not isinstance(width, bool)
        and math.isfinite(width)
        and width > 0
    ):
        node["attrs"][document.COLUMN_WIDTH_ATTRIBUTE] = width
    if node.get("attrs") == {}:
        del node["attrs"]
    return node


# Blocks left out of a public link with the block that holds them.
_LEFT_OUT_BLOCKS = frozenset(
    {
        LIVING_BLOCK,
        document.WHITEBOARD_BLOCK,
        document.DATABASE_VIEW_BLOCK,
        document.HTML_PAGE_BLOCK,
    }
)


def _holds_left_out_block(
    node: Json, shown: Collection[tuple[uuid.UUID, uuid.UUID | None]] = ()
) -> bool:
    """A block whose content is a living block (its nested blocks are the derived content)
    or an embedded whiteboard or database: the whole block is left out."""
    content = node.get("content")
    return isinstance(content, list) and any(
        isinstance(child, dict)
        and child.get("type") in _LEFT_OUT_BLOCKS
        and _chart_ref(child) not in shown
        for child in content
    )


def public_database_blocks(snapshot: Any, *, site: bool) -> set[tuple[uuid.UUID, uuid.UUID | None]]:
    """The database and view of each database block of a page a public reader may receive, by
    the rules of :func:`_node`: not those within a block left out with everything it holds,
    such as a living block (its nested blocks are its derived content) or a node the public
    does not receive, nor, on a link, an embedded whiteboard or HTML page."""
    left_out = {LIVING_BLOCK} if site else _LEFT_OUT_BLOCKS - {document.DATABASE_VIEW_BLOCK}
    found = set()
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        if (ref := _chart_ref(node)) is not None:
            found.add(ref)
            continue
        children = node.get("content")
        if node.get("type") not in NODE_TYPES or not isinstance(children, list):
            continue
        if any(isinstance(child, dict) and child.get("type") in left_out for child in children):
            continue
        pending.extend(children)
    return found


def _chart_ref(node: Json) -> tuple[uuid.UUID, uuid.UUID | None] | None:
    attrs = node.get("attrs")
    if node.get("type") != document.DATABASE_VIEW_BLOCK or not isinstance(attrs, dict):
        return None
    database_id = _uuid(attrs.get(document.DATABASE_ATTRIBUTE))
    view_id = _uuid(attrs.get(document.VIEW_ATTRIBUTE))
    return (database_id, view_id) if database_id is not None else None


async def _public_charts(
    session: AsyncSession,
    publication: Publication,
    stored: dict[uuid.UUID, Json | None],
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    allowed: set[uuid.UUID],
) -> dict[tuple[uuid.UUID, uuid.UUID | None], PublicChart]:
    refs = {
        ref
        for snapshot in stored.values()
        for node in document.nodes(snapshot)
        if (ref := _chart_ref(node)) is not None
    }
    direct = {
        page.id
        for page in publication.pages
        if page.kind == PageKind.DATABASE and page.id in stored
    }
    refs.update((page_id, None) for page_id in direct)
    shared = publication.page_ids
    ids = {database_id for database_id, _ in refs} & shared
    if not ids:
        return {}
    databases = {
        database.id: database
        for database in await session.scalars(select(Database).where(Database.id.in_(ids)))
    }
    views = (
        await session.scalars(
            select(DatabaseView)
            .where(DatabaseView.database_id.in_(ids), DatabaseView.deleted_at.is_(None))
            .order_by(DatabaseView.position, DatabaseView.created_at, DatabaseView.id)
        )
    ).all()
    defaults: dict[uuid.UUID, DatabaseView] = {}
    for view in views:
        if view.page_id is None:
            defaults.setdefault(view.database_id, view)
    # The view of a block counts only in the page served whose block shows it.
    owners = {view.page_id for view in views if view.page_id is not None}
    blocks = {owner: public_database_blocks(stored.get(owner), site=False) for owner in owners}
    by_id = {
        view.id: view
        for view in views
        if view.page_id is None or (view.database_id, view.id) in blocks[view.page_id]
    }
    cached: dict[uuid.UUID, PublicChart] = {}
    shown: dict[tuple[uuid.UUID, uuid.UUID | None], PublicChart] = {}
    reader = None
    for key in refs:
        database_id, view_id = key
        if database_id not in databases:
            continue
        view = by_id.get(view_id) if view_id else None
        if view is None or view.database_id != database_id:
            view = defaults.get(database_id)
        if view is None or view.layout != DatabaseViewLayout.CHART:
            continue
        if reader is None:
            other_pages = shared - stored.keys()
            other_files = set()
            if other_pages and publication.confirmed_attachments != frozenset():
                other_files = await _allowed_attachments(
                    session,
                    publication,
                    _snapshots(publication, other_pages),
                    workspace_id=workspace_id,
                    project_id=project_id,
                )
            reader = Reader(
                project_id=project_id,
                level_rank=publication.ceiling,
                published_pages=shared,
                published_files=allowed | other_files,
                rows_of=publication.rows_of,
            )
        if view.id not in cached:
            compiled = await query.plan_for_reader(
                session,
                reader,
                databases[database_id],
                query.QuerySpec(view_id=view.id, chart_only=True),
            )
            result = (await charts.calculate(session, compiled, public=True)).chart
            # Property ids are for editing; the public renderer only needs their labels.
            result.config = result.config.model_copy(
                update={"axis": None, "split": None, "value": None, "comparison_date": None}
            )
            cached[view.id] = PublicChart(title=view.name, chart=result)
        shown[key] = cached[view.id]
    publication.charts.update(
        {page_id: shown[page_id, None] for page_id in direct if (page_id, None) in shown}
    )
    return shown


def placeholders(content: Json | None) -> dict[str, int]:
    counts = dict.fromkeys(PLACEHOLDERS, 0)
    for node in document.nodes(content):
        if node.get("type") in counts:
            counts[node["type"]] += 1
    return counts


# --- Pages and attachments --------------------------------------------------


def publisher_eligible(link: PublicLink | None):
    """The confirmer's live project access and publishing policy, including two-step."""
    nobody = uuid.UUID(int=0)
    return publishing_access(
        link.workspace_id if link else nobody,
        link.project_id if link else nobody,
        link.confirmed_by_id if link else nobody,
        link.level_rank if link else 0,
    )


def publishing_access(workspace_id, project_id, user_id, level_rank):
    """Current anonymous publishing eligibility of a project's confirmer."""
    scope = permissions.workspace_access_overview(workspace_id).subquery()
    return (
        select(scope.c.user_id)
        .join(User, User.id == scope.c.user_id)
        .join(Workspace, Workspace.id == workspace_id)
        .where(
            get_settings().public_links_enabled,
            scope.c.project_id == project_id,
            scope.c.user_id == user_id,
            scope.c.clearance_rank >= level_rank,
            or_(
                Workspace.settings["require_two_step"].as_boolean().is_not(True),
                User.two_step_enabled_at.is_not(None),
                User.password_hash.is_(None),
            ),
            permissions.may(Action.PUBLISH, workspace_id, scope.c.user_id, scope.c.role, kept=True),
        )
        .exists()
    )


async def publication(
    session: AsyncSession,
    *,
    page_id: uuid.UUID,
    project_id: uuid.UUID,
    ceiling: int,
    include_subpages: bool,
    link: PublicLink | None = None,
    confirmed_pages: Collection[uuid.UUID] | None = None,
    confirmed_attachments: Collection[uuid.UUID] | None = None,
    rows_only: bool = False,
    rows_of: uuid.UUID | None = None,
    content_of: uuid.UUID | None = None,
    limit: int = MAX_PAGES,
) -> Publication | None:
    """The pages and attachments a link on ``page_id`` makes public now.

    ``ceiling`` is the highest level served: the current level of the shared
    page, which must itself be within what was confirmed. ``confirmed_pages``
    and ``confirmed_attachments`` are what a link confirmed; None (for a
    preview) means everything that qualifies now. For a database, ``rows_only``
    keeps its rows without the pages inside them. ``rows_of`` is the signed-in person it
    is for, ``content_of`` the only page whose content is loaded. None when the shared
    page cannot be published at all (gone, trashed, elsewhere, above the ceiling).
    """
    columns = (
        Page.id,
        Page.parent_id,
        Page.title,
        Page.kind,
        Page.position,
        func.coalesce(Page.full_width, inherited_value("full_width")),
        func.coalesce(Page.show_subpages, inherited_value("show_subpages")),
        Page.cover_attachment_id,
        Page.cover_token,
        Page.cover_offset,
        Page.has_inserted_answer,
        Page.content_json
        if content_of is None
        else case((Page.id == content_of, Page.content_json)),
        Page.level_rank,
    )
    grant = []
    if link is not None:
        grant.append(
            select(PublicLink.id)
            .where(
                publisher_eligible(link),
                PublicLink.confirmed_by_id == link.confirmed_by_id,
                PublicLink.level_rank == link.level_rank,
                PublicLink.id == link.id,
                PublicLink.status == PublicLinkStatus.ACTIVE,
                (
                    PublicLink.expires_at.is_(None)
                    | (PublicLink.expires_at > func.clock_timestamp())
                ),
                PublicLink.page_id == page_id,
                PublicLink.project_id == project_id,
                PublicLink.level_rank >= ceiling,
                PublicLink.include_subpages == include_subpages,
                PublicLink.confirmed_at == link.confirmed_at,
                PublicLink.confirmed_page_ids == link.confirmed_page_ids,
                PublicLink.confirmed_attachment_ids == link.confirmed_attachment_ids,
            )
            .exists()
        )

    def publishable(model):
        if session.info.get("legacy_page_sources"):
            return func.cardinality(model.source_ids) == 0
        return ~dependencies.has_inputs(model.id)

    tree = (
        select(Page.id, Page.parent_id)
        .where(
            publishable(Page),
            Page.kind != PageKind.HTML,
            Page.audience_id.is_(None),
            *grant,
            Page.id == page_id,
            Page.trashed_at.is_(None),
            Page.project_id == project_id,
            Page.level_rank == ceiling if link is not None else Page.level_rank <= ceiling,
        )
        .cte("shared", recursive=True)
    )
    if include_subpages:
        child = aliased(Page)
        qualifies = [
            publishable(child),
            child.kind != PageKind.HTML,
            child.project_id == project_id,
            open_to(child.audience_id, rows_of),
            child.trashed_at.is_(None),
            child.level_rank <= ceiling,
        ]
        if confirmed_pages is not None:
            qualifies.append(child.id.in_(list(confirmed_pages)))
        if rows_only:
            qualifies += [child.kind == PageKind.ROW, child.parent_id == page_id]
        tree = tree.union_all(
            select(child.id, child.parent_id)
            .join(tree, child.parent_id == tree.c.id)
            .where(*qualifies)
        )
    rows = (
        await session.execute(
            select(*columns)
            .select_from(Page)
            .join(Project, Project.id == Page.project_id)
            .join(Workspace, Workspace.id == Page.workspace_id)
            .where(Page.id.in_(select(tree.c.id)))
            # The shared page always, then as many as fit, in an order that stays.
            .order_by(Page.id != page_id, Page.position, Page.id)
            .limit(limit + 1)
        )
    ).all()
    truncated, rows = len(rows) > limit, rows[:limit]
    if not any(row.id == page_id for row in rows):
        return None
    shared = {row.id: SharedPage(*row) for row in rows}
    children: dict[uuid.UUID | None, list[SharedPage]] = {}
    for page in shared.values():
        children.setdefault(page.parent_id, []).append(page)
    ordered: list[SharedPage] = []
    pending = [shared[page_id]]
    while pending:
        page = pending.pop(0)
        ordered.append(page)
        kids = sorted(children.get(page.id, []), key=lambda p: (p.position, str(p.id)))
        pending[:0] = kids
    return Publication(
        root=shared[page_id],
        pages=ordered,
        ceiling=ceiling,
        confirmed_attachments=(
            frozenset(confirmed_attachments) if confirmed_attachments is not None else None
        ),
        rows_of=rows_of,
        truncated=truncated,
    )


def _snapshots(
    publication: Publication, page_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, Json | None]:
    # Read with the publication's pages, in the same snapshot as their scope.
    return {
        page.id: page.snapshot
        for page in publication.pages
        if page.id in page_ids and not page.has_inserted_answer
    }


def cover_images(pages: Collection[SharedPage], page_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The images of the covers of some pages: files a link shows, like the ones in the content."""
    return {
        page.cover_attachment_id
        for page in pages
        if page.id in page_ids and page.cover_attachment_id is not None
    }


def public_cover(
    page: SharedPage, attachment_path: AttachmentPath, attachments: Collection[uuid.UUID]
) -> Json | None:
    """The cover of a page of a link: a built-in colour, or its image when the link serves it
    (else no cover, whatever the reason)."""
    if page.cover_attachment_id is not None:
        if page.cover_attachment_id not in attachments:
            return None
        return {
            "token": None,
            "url": attachment_path(page.cover_attachment_id),
            "offset": page.cover_offset,
        }
    if page.cover_token is not None:
        return {"token": page.cover_token, "url": None, "offset": page.cover_offset}
    return None


async def qualifying_attachments(
    session: AsyncSession,
    referenced: set[uuid.UUID],
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    ceiling: int,
) -> set[uuid.UUID]:
    if not referenced:
        return set()
    found = await session.scalars(
        select(Attachment.id).where(
            Attachment.id.in_(referenced),
            Attachment.workspace_id == workspace_id,
            Attachment.project_id == project_id,
            Attachment.level_rank <= ceiling,
            Attachment.audience_id.is_(None),
            Attachment.trashed_at.is_(None),
        )
    )
    return set(found)


async def user_names(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.name).where(User.id.in_(user_ids)))
    return {row.id: row.name for row in rows}


async def _allowed_attachments(
    session: AsyncSession,
    publication: Publication,
    stored: dict[uuid.UUID, Json | None],
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
) -> set[uuid.UUID]:
    referenced = {i for snapshot in stored.values() for i in attachment_ids(snapshot)}
    referenced |= cover_images(publication.pages, stored.keys())
    if publication.confirmed_attachments is not None:
        referenced &= publication.confirmed_attachments
    return await qualifying_attachments(
        session,
        referenced,
        workspace_id=workspace_id,
        project_id=project_id,
        ceiling=publication.ceiling,
    )


async def render(
    session: AsyncSession,
    publication: Publication,
    page_ids: set[uuid.UUID],
    *,
    attachment_path: AttachmentPath,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    include_charts: bool = False,
) -> dict[uuid.UUID, Json | None]:
    """The sanitised content of some pages of a publication.

    Also fills ``publication.attachments`` with the attachments these pages may show.
    """
    stored = _snapshots(publication, page_ids)
    allowed = await _allowed_attachments(
        session, publication, stored, workspace_id=workspace_id, project_id=project_id
    )
    publication.attachments |= allowed
    names = await user_names(
        session, {i for snapshot in stored.values() for i in mentioned_users(snapshot)}
    )
    published_charts = (
        await _public_charts(
            session,
            publication,
            stored,
            workspace_id=workspace_id,
            project_id=project_id,
            allowed=allowed,
        )
        if include_charts
        else {}
    )
    shown = {page.id for page in publication.shown}
    return {
        page_id: sanitize(
            snapshot,
            attachment_path=attachment_path,
            pages=shown,
            attachments=allowed,
            names=names,
            charts=published_charts,
        )
        for page_id, snapshot in stored.items()
    }
