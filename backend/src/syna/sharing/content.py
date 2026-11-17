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
  citations become placeholders without an id; mentions of pages outside the
  link become placeholders; a mention of a person becomes the person's name
  only when that name is already written in the page, otherwise a placeholder;
  comment anchors are removed; attachments keep a link (through the token)
  only when they qualify, otherwise their address is emptied.
* The attachments: those referenced by the pages above, in the trash of
  nobody, in the same project and not above the level of the shared page; for
  a link, only those that were confirmed. Any other file keeps its block with
  an empty address, whatever the reason, so the reader cannot tell why.
"""

import re
import uuid
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.auth.models import User
from syna.pages import document
from syna.pages.models import Page, PageKind
from syna.storage.models import Attachment

# A link never serves more pages than this.
MAX_PAGES = 500

CITATION_PLACEHOLDER = "citationPlaceholder"
MENTION_PLACEHOLDER = "mentionPlaceholder"
PERSON_PLACEHOLDER = "personPlaceholder"
PLACEHOLDERS = (CITATION_PLACEHOLDER, MENTION_PLACEHOLDER, PERSON_PLACEHOLDER)

_ATTACHMENT_URL = re.compile(r"/api/v1/attachments/([0-9a-fA-F-]{36})/content")

type Json = dict[str, Any]


def public_attachment_path(token: str, attachment_id: uuid.UUID) -> str:
    return f"/api/v1/public/shares/{token}/attachments/{attachment_id}"


@dataclass(frozen=True, slots=True)
class SharedPage:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    title: str
    kind: PageKind
    position: int


@dataclass(slots=True)
class Publication:
    """What a link makes public, as of now."""

    root: SharedPage
    # The root first, then the sub-pages in tree order.
    pages: list[SharedPage]
    attachments: set[uuid.UUID] = field(default_factory=set)
    # The attachments confirmed for a link; None for a preview, which shows all.
    confirmed_attachments: frozenset[uuid.UUID] | None = None

    @property
    def page_ids(self) -> set[uuid.UUID]:
        return {page.id for page in self.pages}


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _nodes(snapshot: Any) -> Iterator[Json]:
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            yield node
            pending.append(node.get("content"))


def attachment_ids(snapshot: Any) -> set[uuid.UUID]:
    """The attachments a page shows (see "Attachments" in ``syna.pages.document``)."""
    found = set()
    for node in _nodes(snapshot):
        for value in (node.get("attrs") or {}).values():
            if isinstance(value, str):
                found.update(filter(None, map(_uuid, _ATTACHMENT_URL.findall(value))))
    return found


def mentioned_users(snapshot: Any) -> set[uuid.UUID]:
    found = set()
    for node in _nodes(snapshot):
        if node.get("type") == document.USER_MENTION:
            user_id = _uuid((node.get("attrs") or {}).get(document.USER_ATTRIBUTE))
            if user_id is not None:
                found.add(user_id)
    return found


# --- Sanitising -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Context:
    token: str
    pages: set[uuid.UUID]
    attachments: set[uuid.UUID]
    names: dict[uuid.UUID, str]
    text: str


def sanitize(
    snapshot: Json | None,
    *,
    token: str,
    pages: set[uuid.UUID],
    attachments: set[uuid.UUID],
    names: dict[uuid.UUID, str],
    text: str,
) -> Json | None:
    """The snapshot of a page as the public may read it (see the module docstring)."""
    if not isinstance(snapshot, dict):
        return None
    context = _Context(token, pages, attachments, names, text.casefold())
    return _node(snapshot, context)


def _attr(value: Any, context: _Context) -> Any:
    if not isinstance(value, str) or not _ATTACHMENT_URL.search(value):
        return value
    ids = [_uuid(found) for found in _ATTACHMENT_URL.findall(value)]
    if len(ids) == 1 and ids[0] in context.attachments:
        return public_attachment_path(context.token, ids[0])
    return ""


def _node(node: Json, context: _Context) -> Json:
    node_type = node.get("type")
    attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
    if node_type == document.MEMORY_CITATION:
        return {"type": CITATION_PLACEHOLDER}
    if node_type == document.PAGE_MENTION:
        page_id = _uuid(attrs.get(document.MENTION_ATTRIBUTE))
        if page_id is not None and page_id in context.pages:
            return {"type": document.PAGE_MENTION, "attrs": {"pageId": str(page_id)}}
        return {"type": MENTION_PLACEHOLDER}
    if node_type == document.USER_MENTION:
        name = context.names.get(_uuid(attrs.get(document.USER_ATTRIBUTE)))
        if name and name.casefold() in context.text:
            return {"type": "text", "text": name}
        return {"type": PERSON_PLACEHOLDER}
    result: Json = {
        key: value for key, value in node.items() if key not in ("attrs", "marks", "content")
    }
    if attrs:
        result["attrs"] = {key: _attr(value, context) for key, value in attrs.items()}
    marks = [
        mark
        for mark in node.get("marks") or []
        if isinstance(mark, dict) and not document.is_comment_anchor(mark.get("type"))
    ]
    if marks:
        result["marks"] = marks
    content = node.get("content")
    if isinstance(content, list):
        result["content"] = [_node(child, context) for child in content if isinstance(child, dict)]
    return result


def placeholders(content: Json | None) -> dict[str, int]:
    counts = dict.fromkeys(PLACEHOLDERS, 0)
    for node in _nodes(content):
        if node.get("type") in counts:
            counts[node["type"]] += 1
    return counts


# --- Pages and attachments --------------------------------------------------


async def publication(
    session: AsyncSession,
    *,
    page_id: uuid.UUID,
    project_id: uuid.UUID,
    ceiling: int,
    include_subpages: bool,
    confirmed_pages: Collection[uuid.UUID] | None = None,
    confirmed_attachments: Collection[uuid.UUID] | None = None,
) -> Publication | None:
    """The pages and attachments a link on ``page_id`` makes public now.

    ``ceiling`` is the highest level served: the current level of the shared
    page, which must itself be within what was confirmed. ``confirmed_pages``
    and ``confirmed_attachments`` are what a link confirmed; None (for a
    preview) means everything that qualifies now. None when the shared page
    cannot be published at all (gone, trashed, elsewhere, above the ceiling).
    """
    columns = (Page.id, Page.parent_id, Page.title, Page.kind, Page.position)
    tree = (
        select(Page.id, Page.parent_id)
        .where(
            Page.id == page_id,
            Page.trashed_at.is_(None),
            Page.project_id == project_id,
            Page.level_rank <= ceiling,
        )
        .cte("shared", recursive=True)
    )
    if include_subpages:
        child = aliased(Page)
        qualifies = [child.trashed_at.is_(None), child.level_rank <= ceiling]
        if confirmed_pages is not None:
            qualifies.append(child.id.in_(list(confirmed_pages)))
        tree = tree.union_all(
            select(child.id, child.parent_id)
            .join(tree, child.parent_id == tree.c.id)
            .where(*qualifies)
        )
    rows = (
        await session.execute(
            select(*columns).where(Page.id.in_(select(tree.c.id))).limit(MAX_PAGES)
        )
    ).all()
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
        confirmed_attachments=(
            frozenset(confirmed_attachments) if confirmed_attachments is not None else None
        ),
    )


async def snapshots(
    session: AsyncSession, page_ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[Json | None, str]]:
    rows = await session.execute(
        select(Page.id, Page.content_json, Page.content_text).where(Page.id.in_(page_ids))
    )
    return {row.id: (row.content_json, row.content_text) for row in rows}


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
            Attachment.trashed_at.is_(None),
        )
    )
    return set(found)


async def user_names(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = await session.execute(select(User.id, User.name).where(User.id.in_(user_ids)))
    return {row.id: row.name for row in rows}


async def render(
    session: AsyncSession,
    publication: Publication,
    page_ids: set[uuid.UUID],
    *,
    token: str,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    ceiling: int,
) -> dict[uuid.UUID, Json | None]:
    """The sanitised content of some pages of a publication.

    Also fills ``publication.attachments`` with the attachments these pages may show.
    """
    stored = await snapshots(session, page_ids)
    referenced = {i for snapshot, _ in stored.values() for i in attachment_ids(snapshot)}
    allowed = await qualifying_attachments(
        session, referenced, workspace_id=workspace_id, project_id=project_id, ceiling=ceiling
    )
    if publication.confirmed_attachments is not None:
        allowed &= publication.confirmed_attachments
    publication.attachments |= allowed
    names = await user_names(
        session, {i for snapshot, _ in stored.values() for i in mentioned_users(snapshot)}
    )
    shared = publication.page_ids
    return {
        page_id: sanitize(
            snapshot, token=token, pages=shared, attachments=allowed, names=names, text=text
        )
        for page_id, (snapshot, text) in stored.items()
    }
