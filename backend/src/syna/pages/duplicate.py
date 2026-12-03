"""Duplicating a page, optionally with its sub-pages.

The copy is a new page next to the original: in the same parent, project and level, right after
it, titled "Copy of ...". It is made by someone who may edit the project and reads everything
they copy; the copy is created by them, in the tree, like any page.

What is copied
--------------
* A doc page: title, icon, width, cover and content. The content keeps its ids, so each reader
  of the copy sees exactly what they see in the original (citations, mentions, embedded
  whiteboards, files, people). What belongs to the original alone is left behind: comment
  anchors and living blocks (:func:`syna.pages.document.for_copy`). Revisions are not copied: the
  copy starts its own history.
* With sub-pages: the doc pages and databases under it, in the same order and at their own
  levels, copied the same way. A database shown in the page that is copied with it points at its
  copy.
* A database (see :mod:`syna.databases.duplicate`): schema, views and templates, and with
  sub-pages its rows, only when it is *simple*, that is, none of its properties leads to another
  database (a relation, a rollup). Otherwise it is left out and the answer says so. Duplicating
  such a database itself is refused.
* Whiteboards under a page are not copied: the answer lists them as left out.

Only readable project descendants are copied. The limit is :data:`MAX_PAGES` pages including rows.
"""

import io
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.databases import duplicate as databases
from syna.databases.access import get_database
from syna.errors import ApiError
from syna.pages import service
from syna.pages.models import COVER_KINDS, Page, PageKind
from syna.pages.realtime import rooms
from syna.pages.service import PageAccess
from syna.permissions import Principal, ProjectAccess
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.service import visible_whiteboards
from syna.workspaces.models import Role

# A duplicate never copies more pages than this, rows of databases included.
MAX_PAGES = 200
COPY_PREFIX = "Copy of "
MAX_TITLE = 255


@dataclass(frozen=True, slots=True)
class Skipped:
    """Something under the page that the copy does not have."""

    id: uuid.UUID
    kind: Literal["database", "whiteboard"]
    reason: Literal["linked_database", "whiteboard"]


@dataclass(slots=True)
class Duplicated:
    page: Page
    pages: int = 1
    rows: int = 0
    skipped: list[Skipped] = field(default_factory=list)


def copy_title(title: str) -> str:
    return f"{COPY_PREFIX}{title or 'Untitled'}"[:MAX_TITLE]


class _Bytes:
    """A file already read, offered as an upload."""

    def __init__(self, data: bytes) -> None:
        self._data = io.BytesIO(data)

    async def read(self, size: int = -1) -> bytes:
        return self._data.read(size)


async def copy_cover(
    session: AsyncSession, access: ProjectAccess, source: Page, copy: Page
) -> None:
    """The copy has the cover of the original: the same colour, or its own copy of the image
    (a page owns the image of its cover)."""
    copy.cover_offset = source.cover_offset
    if source.cover_token is not None:
        copy.cover_token = source.cover_token
        return
    if source.cover_attachment_id is None:
        return
    original = await session.get(Attachment, source.cover_attachment_id)
    if original is None or original.trashed_at is not None:
        return
    try:
        data = b"".join([chunk async for chunk in await get_storage().open(original.storage_key)])
    except BlobNotFound:
        return
    attachment = await storage.create_attachment(
        session,
        access,
        _Bytes(data),
        file_name=original.file_name,
        content_type=original.content_type,
        level_rank=copy.level_rank,
        purpose=AttachmentPurpose.COVER,
    )
    copy.cover_attachment_id = attachment.id


async def _new_page(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    source: Page,
    *,
    parent_id: uuid.UUID | None,
    title: str,
) -> Page:
    """A page like ``source`` (kind, icon, width, sections, level, cover) under a parent.

    The copy has no content.
    """
    [page] = await service.create_pages(
        session,
        principal,
        access,
        entries=[(title, source.icon)],
        kind=source.kind,
        parent_id=parent_id,
        level_rank=source.level_rank,
        full_width=source.full_width,
    )
    page.show_subpages = source.show_subpages
    page.show_backlinks = source.show_backlinks
    if source.kind in COVER_KINDS:
        await copy_cover(session, access, source, page)
        await session.flush()
    return page


async def _place_after(session: AsyncSession, original: Page, copy: Page) -> None:
    """Put the copy right after the original among their siblings."""
    siblings = select(Page.id, Page.position).where(
        Page.project_id == original.project_id,
        Page.parent_id.is_not_distinct_from(original.parent_id),
    )
    if original.parent_id is not None:
        siblings = siblings.union_all(
            select(Whiteboard.id, Whiteboard.position).where(
                Whiteboard.project_id == original.project_id,
                Whiteboard.parent_page_id == original.parent_id,
            )
        )
    ordered = [
        row.id
        for row in sorted((await session.execute(siblings)).all(), key=lambda r: (r.position, r.id))
    ]
    following = ordered[ordered.index(original.id) + 1]
    if following != copy.id:
        await service.place(session, copy.project_id, copy.parent_id, copy.id, following)


async def _descendants(session: AsyncSession, source: Page, *conditions: Any) -> list[Page]:
    tree = service._subtree(source.id, *conditions)
    children = list(
        await session.scalars(
            select(Page)
            .where(
                Page.id.in_(select(tree.c.id)),
                Page.id != source.id,
                Page.trashed_at.is_(None),
            )
            .limit(MAX_PAGES)
            .execution_options(populate_existing=True)
        )
    )
    if len(children) >= MAX_PAGES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "page.duplicate_too_large",
            f"This would copy more than {MAX_PAGES} pages: duplicate parts of it instead",
            params={"limit": MAX_PAGES},
        )
    return children


async def duplicate_page(
    session: AsyncSession,
    principal: Principal,
    found: PageAccess,
    *,
    include_subpages: bool,
) -> Duplicated:
    """Copy a page (see the module docstring); the caller commits.

    The caller needs the editor role in the project. Raises 409 ``page.not_duplicable`` for a
    page with an unsupported kind or a database that leads to another database, and 409
    ``page.duplicate_too_large`` when the visible copy would exceed the size limit.
    """
    source = found.page
    if source.kind not in (PageKind.DOC, PageKind.DATABASE, PageKind.HTML):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "page.not_duplicable",
            "Only a document, a database, or an HTML page can be duplicated",
        )
    # Pages the caller cannot see, and private pages, stay out of the copy.
    visible = (
        service.visible_pages(principal)
        .with_only_columns(Page.id)
        .where(Page.trashed_at.is_(None), Page.audience_id.is_(None))
    )
    flushed = {source.id}
    if include_subpages:
        flushed.update(
            page.id for page in await _descendants(session, source, Page.id.in_(visible))
        )
    # Rooms store in their own transactions and need a share lock on the project.
    for page_id in sorted(flushed):
        await rooms.flush(page_id)

    found = await service._relock(session, found, Role.EDITOR, in_trash=False)
    source, access = found.page, found.access
    children: list[Page] = []
    boards: list[Whiteboard] = []
    if include_subpages:
        children = await _descendants(session, source, Page.id.in_(visible))
        if any(page.id not in flushed for page in children):
            raise service._conflict("The subtree changed in the meantime: try again")
        boards = list(
            await session.scalars(
                visible_whiteboards(principal).where(
                    Whiteboard.parent_page_id.in_([source.id, *(p.id for p in children)]),
                    Whiteboard.trashed_at.is_(None),
                )
            )
        )
    if any(page.audience_id is not None for page in [source, *children]):
        raise ApiError(409, "page.private_copy", "Private pages cannot be duplicated")
    copying = {source.id, *(page.id for page in children)}
    await session.execute(
        select(Page.id).where(Page.id.in_(copying)).order_by(Page.id).with_for_update(read=True)
    )
    readable = await session.scalars(
        service.visible_pages(principal)
        .with_only_columns(Page.id)
        .where(Page.id.in_(copying), Page.audience_id.is_(None), Page.trashed_at.is_(None))
    )
    if set(readable) != copying:
        raise ApiError(409, "page.private_copy", "Private pages cannot be duplicated")
    by_parent: dict[uuid.UUID, list[Page | Whiteboard]] = {}
    for item in [*children, *boards]:
        parent = item.parent_page_id if isinstance(item, Whiteboard) else item.parent_id
        assert parent is not None
        by_parent.setdefault(parent, []).append(item)
    for siblings in by_parent.values():
        siblings.sort(key=lambda item: (item.position, item.id))

    title = copy_title(source.title)
    result: Duplicated
    # The pages whose content is copied last, once every database and view has its copy: the
    # original and the copy.
    contents: list[tuple[uuid.UUID, uuid.UUID]] = []
    new_databases: dict[str, str] = {}
    new_views: dict[str, str] = {}

    async def copy_database(
        original: Page, *, parent_id: uuid.UUID | None, title: str, rows: bool
    ) -> Page | None:
        database = await get_database(session, principal, original.id)
        if not databases.is_simple(database.database.properties):
            return None
        page, copied, views = await databases.copy_database(
            session,
            principal,
            database,
            access=access,
            parent_id=parent_id,
            title=title,
            with_rows=rows,
        )
        result.rows += len(copied)
        new_databases[str(original.id)] = str(page.id)
        new_views.update(views)
        for old_row, new_row in copied.items():
            contents.append((old_row, new_row))
            # What hangs under a row is copied with the rows, by the same rules.
            await walk(old_row, new_row)
        return page

    async def walk(old_parent_id: uuid.UUID, new_parent_id: uuid.UUID) -> None:
        for item in by_parent.get(old_parent_id, []):
            if isinstance(item, Whiteboard):
                result.skipped.append(Skipped(item.id, "whiteboard", "whiteboard"))
            elif item.kind in (PageKind.DOC, PageKind.HTML):
                page = await _new_page(
                    session, principal, access, item, parent_id=new_parent_id, title=item.title
                )
                result.pages += 1
                contents.append((item.id, page.id))
                await walk(item.id, page.id)
            elif item.kind is PageKind.DATABASE:
                page = await copy_database(
                    item, parent_id=new_parent_id, title=item.title, rows=True
                )
                if page is None:
                    result.skipped.append(Skipped(item.id, "database", "linked_database"))
                else:
                    result.pages += 1

    root: Page | None
    if source.kind is PageKind.DATABASE:
        result = Duplicated(page=source)
        root = await copy_database(
            source, parent_id=source.parent_id, title=title, rows=include_subpages
        )
        if root is None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "page.not_duplicable",
                "This database leads to another one (a relation or a rollup): "
                "it cannot be duplicated",
            )
    else:
        root = await _new_page(
            session, principal, access, source, parent_id=source.parent_id, title=title
        )
        result = Duplicated(page=root)
        contents.append((source.id, root.id))
        await walk(source.id, root.id)
    result.page = root
    for original_id, copy_id in contents:
        await service.copy_content(
            session,
            original_id,
            copy_id,
            editor_id=access.user_id,
            databases=new_databases,
            views=new_views,
        )
    await _place_after(session, source, root)
    await events.emit(
        session,
        "page.duplicate",
        workspace_id=root.workspace_id,
        target_type="page",
        target_id=root.id,
        metadata={
            "source_id": source.id,
            "include_subpages": include_subpages,
            "pages": result.pages,
            "rows": result.rows,
            "skipped": len(result.skipped),
        },
    )
    return result
