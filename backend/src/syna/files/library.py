"""The files of a project as its Files tab shows them, for one reader.

A file is an attachment of the project that is a file in memory, a file added to
a page or a file imported into one (``syna.storage.models.LISTED_PURPOSES``).
Every answer is built on :func:`_files`: the files the caller can read (a file in
memory as the memory reads it), with what is derived from them computed over
those rows only. So nothing the caller cannot read enters a count, a set of
identical files (twins), the pages a file is used in, a batch or a summary:

* ``used_count``: the pages the caller can open that show the file, outside the
  trash and the rules hidden from them, including files shown in row cells;
* ``twins``: the files with the same content; the first of them, used ones
  first then the oldest, is kept and the other unused ones are its copies;
* ``batch_id``: the upload batch, as the caller sees it: an automatic batch is made of
  the readable files of one uploader each less than 90 seconds after the previous one,
  whatever was stored for them, so a file the caller cannot read never joins two they
  can nor splits them; a batch the uploader named stays as stored. The id is made from
  the uploader or the stored batch and the first readable file of the batch, so it says
  nothing of either.

Used, unused and copies split the files: their counts add up to the total.
"""

import dataclasses
import enum
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import (
    CTE,
    ColumnElement,
    Select,
    String,
    Text,
    Uuid,
    and_,
    case,
    cast,
    distinct,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, permissions
from syna.auth.models import User
from syna.auth.principal import principal_of_session, principal_of_token, still_valid
from syna.databases.models import Database, DatabaseRow
from syna.errors import ApiError
from syna.feed_pagination import FeedCursor
from syna.files.models import MemoryFile
from syna.files.schemas import (
    FileBatchCopyOf,
    FileBatchOut,
    FileBatchPage,
    FileCopyOf,
    FileDetailOut,
    FileExtraction,
    FileInsertOut,
    FileKind,
    FileOrigin,
    FilePageOut,
    FilePageRef,
    FilesSummary,
    FileTotal,
    FileUploader,
    FileUsage,
    OriginFacet,
    ProjectFileOut,
    ProjectFilePage,
    RecentFiles,
    TypeFacet,
    TypeGroup,
    UploaderFacet,
    UploaderKind,
)
from syna.imports.models import ImportAsset
from syna.memory import access as memory_access
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import page_content
from syna.pages.models import DOCUMENT_KINDS, Page, PageReference, ReferenceTarget
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms
from syna.pages.service import visible_pages
from syna.permissions import Principal, Role
from syna.storage import service as storage
from syna.storage.download import INLINE_TYPES
from syna.storage.models import (
    LISTED_PURPOSES,
    PAGE_FILE_PURPOSES,
    Attachment,
    AttachmentPurpose,
)
from syna.workspaces import hold, people
from syna.workspaces.models import Project, Workspace, WorkspaceKind
from syna.workspaces.service import ensure_level_exists

LARGE_BYTES = 10 * 2**20
MAX_BATCH_FILES = 24
MAX_DETAIL_PAGES = 50
_RECENT = timedelta(days=7)
_OLD = func.make_interval(0, 6)

_ORIGINS = {
    AttachmentPurpose.MEMORY_FILE: FileOrigin.UPLOAD,
    AttachmentPurpose.PAGE: FileOrigin.PAGE,
    AttachmentPurpose.IMPORT_ASSET: FileOrigin.IMPORT,
}
_PURPOSES = {origin: purpose for purpose, origin in _ORIGINS.items()}

_DOC_TYPES = (
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.oasis.opendocument.text",
    "application/rtf",
    "text/plain",
    "text/markdown",
)
_SHEET_TYPES = (
    "text/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.oasis.opendocument.spreadsheet",
)
_ARCHIVE_TYPES = (
    "application/zip",
    "application/x-tar",
    "application/gzip",
    "application/x-7z-compressed",
    "application/vnd.rar",
)


class FileState(enum.StrEnum):
    LIVE = "live"
    TRASH = "trash"


class FileLens(enum.StrEnum):
    USED = "used"
    UNUSED = "unused"
    COPIES = "copies"
    DUPLICATES = "duplicates"
    OLD = "old"
    LARGE = "large"


class FileSort(enum.StrEnum):
    DATE = "date"
    NAME = "name"
    SIZE = "size"
    UPLOADER = "uploader"
    USED = "used"


class SortOrder(enum.StrEnum):
    ASC = "asc"
    DESC = "desc"


def _not_found() -> ApiError:
    return ApiError(404, "file.not_found", "File not found")


def _type_group(file_type, content_type, name) -> ColumnElement[str]:
    extension = func.lower(func.substring(name, r"\.([^.]+)$"))
    return case(
        (or_(file_type == "image", content_type.startswith("image/")), TypeGroup.IMAGE.value),
        (
            or_(file_type == "pdf", content_type == "application/pdf", extension == "pdf"),
            TypeGroup.PDF.value,
        ),
        (
            or_(file_type == "html", content_type == "text/html", extension.in_(("html", "htm"))),
            TypeGroup.HTML.value,
        ),
        (
            or_(
                file_type == "csv",
                content_type.in_(_SHEET_TYPES),
                extension.in_(("csv", "xls", "xlsx", "ods", "numbers")),
            ),
            TypeGroup.SHEET.value,
        ),
        (
            or_(
                file_type.in_(("docx", "markdown", "text")),
                content_type.in_(_DOC_TYPES),
                extension.in_(("doc", "docx", "odt", "rtf", "txt", "md", "pages")),
            ),
            TypeGroup.DOC.value,
        ),
        (
            or_(
                file_type == "archive",
                content_type.in_(_ARCHIVE_TYPES),
                extension.in_(("zip", "tar", "gz", "tgz", "7z", "rar")),
            ),
            TypeGroup.ARCHIVE.value,
        ),
        else_=TypeGroup.OTHER.value,
    )


def _file_pages(principal: Principal) -> Select:
    """Distinct readable pages showing each attachment in the body or an active files cell."""
    direct = select(PageReference.page_id, PageReference.target_id.label("attachment_id")).where(
        PageReference.target_type == ReferenceTarget.ATTACHMENT
    )
    citations = (
        select(PageReference.page_id, MemoryFile.attachment_id)
        .join(MemoryFile, MemoryFile.item_id == PageReference.target_id)
        .where(PageReference.target_type == ReferenceTarget.MEMORY_ITEM)
    )
    props = func.jsonb_array_elements(Database.properties).table_valued("value")
    prop = props.c.value.cast(JSONB)
    cell = DatabaseRow.values[prop["id"].astext]
    elements = func.jsonb_array_elements_text(
        case((func.jsonb_typeof(cell) == "array", cell), else_=literal([], JSONB))
    ).table_valued("value")
    attachment_id = case(
        (func.pg_input_is_valid(elements.c.value, "uuid"), cast(elements.c.value, Uuid))
    )
    cells = (
        select(DatabaseRow.id, attachment_id)
        .join(Page, Page.id == DatabaseRow.id)
        .join(Database, Database.id == Page.parent_id)
        .join(props, true())
        .join(elements, true())
        .where(prop["type"].astext == "files", prop["deleted_at"].astext.is_(None))
    )
    refs = direct.union_all(citations, cells).subquery()
    return (
        visible_pages(principal)
        .with_only_columns(Page.id, Page.title, Page.updated_at, refs.c.attachment_id)
        .join(refs, refs.c.page_id == Page.id)
        .where(Page.trashed_at.is_(None), ~derived.hidden_rules(Page.id).exists())
        .distinct()
    )


async def _files(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, state: FileState
) -> CTE:
    """The files of the project the caller can read, live or in the trash (editors)."""
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    if state is FileState.LIVE:
        visible = and_(
            Attachment.trashed_at.is_(None),
            or_(
                and_(MemoryItem.id.is_(None), Attachment.purpose.in_(PAGE_FILE_PURPOSES)),
                memory_access.readable(principal, scope),
            ),
        )
    else:
        visible = and_(
            Attachment.trashed_at.is_not(None),
            or_(
                Attachment.trashed_at > func.now() - storage.TRASH_RETENTION,
                Attachment.workspace_id.in_(hold.held()),
            ),
            or_(
                and_(
                    MemoryItem.id.is_(None),
                    Attachment.purpose.in_(PAGE_FILE_PURPOSES),
                    scope.c.role.in_(memory_access.EDITOR_ROLES),
                ),
                and_(
                    MemoryItem.trashed_at.is_not(None), memory_access.manageable(principal, scope)
                ),
            ),
        )
    showing = _file_pages(principal).subquery()
    usage = (
        select(showing.c.attachment_id, func.count().label("used_count"))
        .where(
            showing.c.attachment_id.in_(
                select(Attachment.id).where(Attachment.project_id == project_id)
            )
        )
        .group_by(showing.c.attachment_id)
        .subquery()
    )
    known = await people.limits(session, principal)
    # Who added a file in the place it was imported from and has no account here.
    brought_by = (
        select(ImportAsset.origin["author"].astext)
        .where(ImportAsset.attachment_id == Attachment.id, Attachment.created_by_id.is_(None))
        .scalar_subquery()
    )
    base = (
        select(
            Attachment.id.label("attachment_id"),
            MemoryItem.id.label("item_id"),
            func.coalesce(MemoryItem.id, Attachment.id).label("id"),
            Attachment.purpose,
            Attachment.file_name.label("name"),
            Attachment.content_type,
            MemoryFile.file_type,
            _type_group(MemoryFile.file_type, Attachment.content_type, Attachment.file_name).label(
                "type_group"
            ),
            Attachment.size_bytes,
            Attachment.level_rank,
            Attachment.created_at,
            Attachment.created_by_id,
            Attachment.created_by_token_id,
            Attachment.client_name,
            func.coalesce(people.named(known, Attachment.workspace_id), brought_by).label(
                "user_name"
            ),
            func.coalesce(Attachment.upload_batch_id, Attachment.id).label("stored_batch"),
            Attachment.upload_batch_chosen.label("batch_chosen"),
            Attachment.sha256,
            Attachment.trashed_at,
            func.coalesce(usage.c.used_count, 0).label("used_count"),
            MemoryFile.extraction_state,
            MemoryFile.extraction_detail,
            MemoryFile.extraction_requested_at,
            MemoryFile.extracted_at,
            MemoryFile.page_count,
            MemoryFile.scanned_pages,
            MemoryFile.truncated,
        )
        .select_from(Attachment)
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
        .outerjoin(MemoryFile, MemoryFile.attachment_id == Attachment.id)
        .outerjoin(MemoryItem, MemoryItem.id == MemoryFile.item_id)
        .outerjoin(usage, usage.c.attachment_id == Attachment.id)
        .outerjoin(User, User.id == Attachment.created_by_id)
        .where(
            Attachment.project_id == project_id,
            Attachment.purpose.in_(LISTED_PURPOSES),
            visible,
        )
        .cte("visible_files")
    )
    batched = _batched(base)
    b = batched.c
    twins = {
        "partition_by": b.sha256,
        "order_by": ((b.used_count > 0).desc(), b.created_at, b.attachment_id),
    }
    return select(
        batched,
        func.count().over(partition_by=b.sha256).label("twins"),
        func.row_number().over(**twins).label("rank"),
        func.first_value(b.id).over(**twins).label("keeper_id"),
        func.first_value(b.name).over(**twins).label("keeper_name"),
        func.first_value(b.batch_id).over(**twins).label("keeper_batch"),
    ).cte("project_files")


def _batched(files: CTE) -> CTE:
    """The files with the id of their batch as the caller sees it (the module's ``batch_id``)."""
    f = files.c
    stored = cast(f.stored_batch, Text)
    group = case(
        (f.batch_chosen, "c:" + stored),
        else_=func.coalesce("a:" + _uploader_key(f), "b:" + stored),
    )
    grouped = select(files, group.label("batch_group")).cte("batch_groups")
    g = grouped.c
    order = (g.created_at, g.attachment_id)
    previous = func.lag(g.created_at).over(partition_by=g.batch_group, order_by=order)
    cut = and_(~g.batch_chosen, g.created_at - previous > storage.BATCH_WINDOW)
    starts = select(grouped, case((cut, 1), else_=0).label("starts")).cte("batch_starts")
    s = starts.c
    part = func.sum(s.starts).over(
        partition_by=s.batch_group, order_by=(s.created_at, s.attachment_id)
    )
    parts = select(starts, part.label("part")).cte("batch_parts")
    p = parts.c
    first = func.first_value(cast(p.attachment_id, Text)).over(
        partition_by=(p.batch_group, p.part), order_by=(p.created_at, p.attachment_id)
    )
    batch_id = cast(func.md5(p.batch_group + "/" + first), Uuid)
    return select(parts, batch_id.label("batch_id")).cte("batched_files")


def _is_copy(f) -> ColumnElement[bool]:
    return and_(f.twins > 1, f.rank > 1, f.used_count == 0)


def _is_old(f) -> ColumnElement[bool]:
    return and_(f.created_at < func.now() - _OLD, f.used_count == 0)


def _is_agent(f) -> ColumnElement[bool]:
    return or_(f.created_by_token_id.is_not(None), f.client_name.is_not(None))


def _lens(f, lens: FileLens) -> ColumnElement[bool]:
    match lens:
        case FileLens.USED:
            return f.used_count > 0
        case FileLens.UNUSED:
            return and_(f.used_count == 0, f.rank == 1)
        case FileLens.COPIES:
            return _is_copy(f)
        case FileLens.DUPLICATES:
            return f.twins > 1
        case FileLens.OLD:
            return _is_old(f)
        case FileLens.LARGE:
            return f.size_bytes > LARGE_BYTES


def _uploader_key(f) -> ColumnElement[str | None]:
    return case(
        (f.created_by_token_id.is_not(None), "t:" + cast(f.created_by_token_id, String)),
        (f.created_by_id.is_not(None), "u:" + cast(f.created_by_id, String)),
        else_=None,
    )


@dataclass(frozen=True, slots=True)
class FileFilters:
    """What narrows the files of a project, on top of what the caller can read."""

    query: str | None = None
    lens: FileLens | None = None
    types: Sequence[TypeGroup] = ()
    origins: Sequence[FileOrigin] = ()
    uploader: str | None = None
    agent: bool | None = None
    batch_id: uuid.UUID | None = None

    def where(self, f) -> list[ColumnElement[bool]]:
        found: list[ColumnElement[bool]] = []
        if self.query and self.query.strip():
            found.append(f.name.icontains(self.query.strip(), autoescape=True))
        if self.lens is not None:
            found.append(_lens(f, self.lens))
        if self.types:
            found.append(f.type_group.in_([value.value for value in self.types]))
        if self.origins:
            found.append(f.purpose.in_([_PURPOSES[origin] for origin in self.origins]))
        if self.uploader is not None:
            found.append(_uploader_key(f) == self.uploader)
        if self.agent is not None:
            found.append(_is_agent(f) if self.agent else ~_is_agent(f))
        if self.batch_id is not None:
            found.append(f.batch_id == self.batch_id)
        return found


# --- Output -----------------------------------------------------------------


def _uploader(row: Any) -> FileUploader:
    agent = row.created_by_token_id is not None or row.client_name is not None
    if row.created_by_token_id is not None:
        key = f"t:{row.created_by_token_id}"
    elif row.created_by_id is not None:
        key = f"u:{row.created_by_id}"
    else:
        key = None
    return FileUploader(
        key=key,
        kind=UploaderKind.AGENT if agent else UploaderKind.PERSON,
        user_id=row.created_by_id,
        name=row.client_name if agent and row.client_name else row.user_name,
        client_name=row.client_name,
        owner_name=row.user_name if agent else None,
    )


def _out(row: Any, first_pages: dict[uuid.UUID, FilePageRef]) -> ProjectFileOut:
    copy = row.twins > 1 and row.rank > 1 and row.used_count == 0
    extraction = None
    if row.extraction_state is not None:
        extraction = FileExtraction(
            state=row.extraction_state,
            detail=row.extraction_detail,
            requested_at=row.extraction_requested_at,
            finished_at=row.extracted_at,
            page_count=row.page_count,
            scanned_pages=row.scanned_pages,
            truncated=row.truncated,
        )
    return ProjectFileOut(
        id=row.id,
        kind=FileKind.UPLOAD if row.item_id is not None else FileKind.PAGE,
        origin=_ORIGINS[row.purpose],
        item_id=row.item_id,
        attachment_id=row.attachment_id,
        name=row.name,
        content_type=row.content_type,
        file_type=row.file_type,
        type_group=row.type_group,
        size_bytes=row.size_bytes,
        level_rank=row.level_rank,
        created_at=row.created_at,
        uploader=_uploader(row),
        batch_id=row.batch_id,
        used_in=FileUsage(count=row.used_count, first=first_pages.get(row.attachment_id)),
        copy_of=FileCopyOf(id=row.keeper_id, name=row.keeper_name) if copy else None,
        twins=row.twins,
        old=row.used_count == 0 and row.is_old,
        large=row.size_bytes > LARGE_BYTES,
        trash_with_page=row.purpose == AttachmentPurpose.IMPORT_ASSET,
        trashed_at=row.trashed_at,
        purge_at=row.trashed_at + storage.TRASH_RETENTION if row.trashed_at else None,
        extraction=extraction,
    )


def _rows(files: CTE) -> Select:
    f = files.c
    return select(files, (f.created_at < func.now() - _OLD).label("is_old"))


async def _first_pages(
    session: AsyncSession, principal: Principal, rows: Sequence[Any]
) -> dict[uuid.UUID, FilePageRef]:
    """For each used file, by attachment id, the most recently updated page showing it."""
    attachments = [row.attachment_id for row in rows if row.used_count]
    if not attachments:
        return {}
    pages = _file_pages(principal).subquery()
    shown = await session.execute(
        select(pages)
        .where(pages.c.attachment_id.in_(attachments))
        .order_by(pages.c.updated_at.desc(), pages.c.id)
    )
    found: dict[uuid.UUID, FilePageRef] = {}
    for row in shown:
        found.setdefault(row.attachment_id, FilePageRef(id=row.id, title=row.title))
    return found


# --- Listing ----------------------------------------------------------------


class _FilesCursor(FeedCursor):
    sort: FileSort
    order: SortOrder
    value: int | str
    id: uuid.UUID


class _BatchesCursor(FeedCursor):
    started_at: datetime
    id: uuid.UUID


def _invalid_cursor() -> ApiError:
    return ApiError(422, "feed.cursor", "Invalid feed cursor")


def _sort_column(f, sort: FileSort) -> ColumnElement[Any]:
    match sort:
        case FileSort.DATE:
            return f.created_at
        case FileSort.NAME:
            return func.lower(f.name)
        case FileSort.SIZE:
            return f.size_bytes
        case FileSort.UPLOADER:
            return func.lower(func.coalesce(f.client_name, f.user_name, ""))
        case FileSort.USED:
            return f.used_count


async def list_files(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    *,
    state: FileState = FileState.LIVE,
    filters: FileFilters = FileFilters(),
    sort: FileSort = FileSort.DATE,
    order: SortOrder = SortOrder.DESC,
    cursor: str | None = None,
    limit: int = 50,
) -> ProjectFilePage:
    """A page of the files of a project, keyset by the sort value and the attachment id."""
    files = await _files(session, principal, project_id, state)
    f = files.c
    column = _sort_column(f, sort)
    descending = order is SortOrder.DESC
    stmt = _rows(files).add_columns(column.label("sort_value")).where(*filters.where(f))
    if cursor is not None:
        after = _FilesCursor.decode(cursor)
        if (after.sort, after.order) != (sort, order):
            raise _invalid_cursor()
        value: Any = after.value
        if sort is FileSort.DATE:
            try:
                value = datetime.fromisoformat(str(value))
            except ValueError:
                raise _invalid_cursor() from None
        key, bound = tuple_(column, f.attachment_id), tuple_(literal(value), literal(after.id))
        stmt = stmt.where(key < bound if descending else key > bound)
    ordering = (column, f.attachment_id)
    stmt = stmt.order_by(*(c.desc() if descending else c.asc() for c in ordering))
    rows = (await session.execute(stmt.limit(limit + 1))).all()
    more, rows = len(rows) > limit, rows[:limit]
    first_pages = await _first_pages(session, principal, rows)
    next_cursor = None
    if more:
        last = rows[-1]
        value = last.sort_value.isoformat() if sort is FileSort.DATE else last.sort_value
        next_cursor = _FilesCursor(
            sort=sort, order=order, value=value, id=last.attachment_id
        ).encode()
    return ProjectFilePage(files=[_out(row, first_pages) for row in rows], next_cursor=next_cursor)


async def _batch_pages(
    session: AsyncSession, principal: Principal, files: CTE, batch_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, FilePageRef]:
    """For each batch, the page that shows most of its files, the latest updated first."""
    if not batch_ids:
        return {}
    f = files.c
    pages = _file_pages(principal).subquery()
    shown = func.count(distinct(f.attachment_id))
    rows = await session.execute(
        select(f.batch_id, pages.c.id, pages.c.title)
        .select_from(files)
        .join(pages, pages.c.attachment_id == f.attachment_id)
        .where(f.batch_id.in_(batch_ids))
        .group_by(f.batch_id, pages.c.id, pages.c.title, pages.c.updated_at)
        .order_by(f.batch_id, shown.desc(), pages.c.updated_at.desc(), pages.c.id)
    )
    found: dict[uuid.UUID, FilePageRef] = {}
    for row in rows:
        found.setdefault(row.batch_id, FilePageRef(id=row.id, title=row.title))
    return found


async def list_batches(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    *,
    state: FileState = FileState.LIVE,
    filters: FileFilters = FileFilters(),
    cursor: str | None = None,
    limit: int = 20,
) -> FileBatchPage:
    """The upload batches of the files that pass the filters, newest first.

    A batch whose readable files are all unused copies of the files of one earlier batch
    is a duplicate of that batch, whatever the filters show of either.
    """
    files = await _files(session, principal, project_id, state)
    f = files.c
    where = filters.where(f)
    # When a batch started and what its files are copies of: over all its readable files,
    # whatever the filters show of it.
    whole = (
        select(
            f.batch_id,
            func.min(f.created_at).label("started_at"),
            func.bool_and(_is_copy(f)).label("all_copies"),
            func.count(distinct(f.keeper_batch)).label("keepers"),
            func.min(cast(f.keeper_batch, Text)).label("keeper_batch"),
        )
        .group_by(f.batch_id)
        .subquery("whole_batches")
    )
    shown = (
        select(
            f.batch_id,
            func.count().label("file_count"),
            func.sum(f.size_bytes).label("total_bytes"),
            func.count().filter(f.used_count > 0).label("used_count"),
        )
        .where(*where)
        .group_by(f.batch_id)
        .subquery("shown_batches")
    )
    earlier_batches = whole.alias("earlier_batches")
    w, earlier = whole.c, earlier_batches.c
    page = (
        select(
            shown,
            w.started_at,
            case(
                (
                    and_(
                        w.all_copies,
                        w.keepers == 1,
                        w.keeper_batch != cast(w.batch_id, Text),
                        earlier.started_at < w.started_at,
                    ),
                    earlier.batch_id,
                )
            ).label("original_id"),
            earlier.started_at.label("original_started_at"),
        )
        .join(whole, w.batch_id == shown.c.batch_id)
        .outerjoin(earlier_batches, earlier.batch_id == cast(w.keeper_batch, Uuid))
    )
    if cursor is not None:
        after = _BatchesCursor.decode(cursor)
        page = page.where(
            tuple_(w.started_at, w.batch_id) < tuple_(literal(after.started_at), literal(after.id))
        )
    page = page.order_by(w.started_at.desc(), w.batch_id.desc()).limit(limit + 1).cte("batch_page")
    b = page.c
    # Headers and files in one statement: what is trashed meanwhile leaves no batch empty.
    numbered = (
        _rows(files)
        .add_columns(
            b.started_at.label("batch_started_at"),
            b.file_count.label("batch_files"),
            b.total_bytes.label("batch_bytes"),
            b.used_count.label("batch_used"),
            b.original_id,
            b.original_started_at,
            func.row_number()
            .over(partition_by=f.batch_id, order_by=(f.created_at, f.name, f.attachment_id))
            .label("position"),
        )
        .join(page, b.batch_id == f.batch_id)
        .where(*where)
        .subquery("batch_files")
    )
    n = numbered.c
    rows = (
        await session.execute(
            select(numbered)
            .where(n.position <= MAX_BATCH_FILES)
            .order_by(n.batch_started_at.desc(), n.batch_id.desc(), n.position)
        )
    ).all()
    in_batch: dict[uuid.UUID, list[Any]] = {}
    for row in rows:
        in_batch.setdefault(row.batch_id, []).append(row)
    more = len(in_batch) > limit
    batches = list(in_batch.values())[:limit]
    rows = [row for listed in batches for row in listed]
    first_pages = await _first_pages(session, principal, rows)
    originals = {listed[0].original_id for listed in batches if listed[0].original_id}
    summary = await _batch_pages(
        session, principal, files, list({*(listed[0].batch_id for listed in batches), *originals})
    )
    out = []
    for listed in batches:
        batch = listed[0]
        out.append(
            FileBatchOut(
                id=batch.batch_id,
                uploader=_uploader(batch),
                started_at=batch.batch_started_at,
                file_count=batch.batch_files,
                total_bytes=batch.batch_bytes,
                used_count=batch.batch_used,
                used_summary_page=summary.get(batch.batch_id),
                duplicate_of=FileBatchCopyOf(
                    id=batch.original_id,
                    started_at=batch.original_started_at,
                    page=summary.get(batch.original_id),
                )
                if batch.original_id is not None
                else None,
                files=[_out(row, first_pages) for row in listed],
                more=batch.batch_files > len(listed),
            )
        )
    next_cursor = None
    if more:
        last = batches[-1][0]
        next_cursor = _BatchesCursor(started_at=last.batch_started_at, id=last.batch_id).encode()
    return FileBatchPage(batches=out, next_cursor=next_cursor)


# --- Summary and detail -----------------------------------------------------


async def summarize(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    *,
    state: FileState = FileState.LIVE,
    origins: Sequence[FileOrigin] = (),
) -> FilesSummary:
    """How many files the caller can read and how they are used, with the facets of filters.

    The origins facet counts every origin, whatever ``origins`` chooses.
    """
    files = await _files(session, principal, project_id, state)
    f = files.c
    where = FileFilters(origins=origins).where(f)
    recent = f.created_at > func.now() - _RECENT
    lenses = {
        "used": f.used_count > 0,
        "unused": _lens(f, FileLens.UNUSED),
        "copies": _is_copy(f),
        "old": _is_old(f),
        "large": _lens(f, FileLens.LARGE),
    }
    columns = [func.count(), func.coalesce(func.sum(f.size_bytes), 0)]
    columns += [func.count().filter(recent), func.count().filter(and_(recent, _is_agent(f)))]
    for condition in lenses.values():
        columns += [
            func.count().filter(condition),
            func.coalesce(func.sum(f.size_bytes).filter(condition), 0),
        ]
    totals = (await session.execute(select(*columns).where(*where))).one()
    by_lens = {
        name: FileTotal(count=totals[4 + 2 * index], bytes=totals[5 + 2 * index])
        for index, name in enumerate(lenses)
    }
    types = await session.execute(
        select(f.type_group, func.count())
        .where(*where)
        .group_by(f.type_group)
        .order_by(func.count().desc(), f.type_group)
    )
    purposes = await session.execute(
        select(f.purpose, func.count()).group_by(f.purpose).order_by(f.purpose)
    )
    key = _uploader_key(f)
    uploaders = await session.execute(
        select(
            key.label("key"),
            func.bool_or(_is_agent(f)).label("agent"),
            func.max(f.client_name).label("client_name"),
            func.max(f.user_name).label("user_name"),
            func.count().label("count"),
        )
        .where(*where, key.is_not(None))
        .group_by(key)
        .order_by(func.count().desc(), key)
    )
    return FilesSummary(
        total=FileTotal(count=totals[0], bytes=totals[1]),
        recent_7d=RecentFiles(count=totals[2], by_agents=totals[3]),
        **by_lens,
        types=[TypeFacet(type_group=row[0], count=row[1]) for row in types],
        origins=[OriginFacet(origin=_ORIGINS[row[0]], count=row[1]) for row in purposes],
        uploaders=[
            UploaderFacet(
                key=row.key,
                kind=UploaderKind.AGENT if row.agent else UploaderKind.PERSON,
                name=(row.client_name or row.user_name) if row.agent else row.user_name,
                owner_name=row.user_name if row.agent else None,
                count=row.count,
            )
            for row in uploaders
        ],
    )


async def _one(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    state: FileState,
) -> Any:
    files = await _files(session, principal, project_id, state)
    row = (await session.execute(_rows(files).where(files.c.id == file_id))).one_or_none()
    if row is None:
        raise _not_found()
    return row


async def get_file(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    *,
    state: FileState = FileState.LIVE,
) -> FileDetailOut:
    """A file of the project with the pages the caller can open that show it."""
    row = await _one(session, principal, project_id, file_id, state)
    usage = _file_pages(principal).subquery()
    showing = select(usage.c.id).where(usage.c.attachment_id == row.attachment_id)
    pages = (
        await session.scalars(
            visible_pages(principal)
            .where(Page.id.in_(showing), Page.trashed_at.is_(None))
            .order_by(Page.updated_at.desc(), Page.id)
            .limit(MAX_DETAIL_PAGES)
        )
    ).all()
    first = {row.attachment_id: FilePageRef(id=pages[0].id, title=pages[0].title)} if pages else {}
    return FileDetailOut(
        **_out(row, first).model_dump(),
        pages=[
            FilePageOut(
                id=page.id,
                title=page.title,
                icon=page.icon,
                level_rank=page.level_rank,
                updated_at=page.updated_at,
            )
            for page in pages
        ],
        page_count=row.used_count,
    )


# --- Trash and restore ------------------------------------------------------


async def _targets(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_ids: Sequence[uuid.UUID],
    state: FileState,
) -> list[Any]:
    """The files by id, in id order; 404 ``file.not_found`` when one is out of reach.

    Their rows (the memory item of a file in memory, else the attachment) and the caller's
    grants stay locked until the transaction ends, and the files are looked up again under
    the locks: a file moved, raised or trashed meanwhile is out of reach, not changed where
    it went.
    """
    wanted = sorted(set(file_ids))

    async def lookup() -> dict[uuid.UUID, Any]:
        f = (await _files(session, principal, project_id, state)).c
        found = {
            row.id: row
            for row in await session.execute(
                select(f.id, f.item_id, f.attachment_id).where(
                    f.id.in_(wanted), f.purpose != AttachmentPurpose.IMPORT_ASSET
                )
            )
        }
        missing = [str(file_id) for file_id in wanted if file_id not in found]
        if missing:
            raise _not_found_ids(missing)
        return found

    found = await lookup()
    item_ids = sorted(row.item_id for row in found.values() if row.item_id is not None)
    attachment_ids = sorted(row.attachment_id for row in found.values() if row.item_id is None)
    workspace_id = await session.scalar(
        select(Project.workspace_id).where(Project.id == project_id)
    )
    assert workspace_id is not None
    await permissions.lock_membership(session, principal, workspace_id)
    for model, ids in ((MemoryItem, item_ids), (Attachment, attachment_ids)):
        if ids:
            await session.execute(
                select(model.id).where(model.id.in_(ids)).order_by(model.id).with_for_update()
            )
    found = await lookup()
    return [found[file_id] for file_id in wanted]


async def raise_file_level(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    level_rank: int,
) -> tuple[Attachment | MemoryItem, uuid.UUID]:
    """Raise a live file in place, through its memory item when it has one."""
    files = (await _files(session, principal, project_id, FileState.LIVE)).c
    key = await session.scalar(
        select(files.id).where(or_(files.id == file_id, files.attachment_id == file_id))
    )
    if key is None:
        raise _not_found()
    [target] = await _targets(session, principal, project_id, [key], FileState.LIVE)
    attachment, _ = await storage.get_visible(session, principal, target.attachment_id, lock=True)
    if attachment.project_id != project_id:
        raise _not_found()
    if (
        await session.scalar(select(Workspace.kind).where(Workspace.id == attachment.workspace_id))
        is WorkspaceKind.PERSONAL
    ):
        raise ApiError(
            422, "file.level_unsupported", "Files in a personal workspace cannot be reclassified"
        )
    if attachment.level_rank is not None and level_rank < attachment.level_rank:
        raise ApiError(422, "file.lowering", "The new file level must be higher")
    if target.item_id is None:
        access = await permissions.require_project_access(
            session, principal, project_id, Role.EDITOR
        )
        await ensure_level_exists(session, attachment.workspace_id, level_rank)
        permissions.ensure_can_assign_level(access, level_rank)
        previous = attachment.level_rank
        if level_rank == previous:
            raise ApiError(422, "file.level_unchanged", "The file already has this level")
        attachment.level_rank = level_rank
        await session.flush()
        await events.emit(
            session,
            "attachment.raise_level",
            workspace_id=attachment.workspace_id,
            target_type="attachment",
            target_id=attachment.id,
            metadata={"project_id": project_id, "from": previous, "to": level_rank},
        )
        return attachment, attachment.id
    change = await memory.raise_level(session, principal, target.item_id, level_rank)
    return change.item, target.attachment_id


def _not_found_ids(ids: Sequence[str]) -> ApiError:
    return ApiError(404, "file.not_found", "File not found", params={"ids": list(ids)})


async def _each(
    targets: Sequence[Any], change: Callable[[Any], Awaitable[None]]
) -> list[uuid.UUID]:
    """Change each locked target; one that turns out out of reach answers ``file.not_found``."""
    for target in targets:
        try:
            await change(target)
        except HTTPException as exc:
            if exc.status_code not in (404, 409):
                raise
            raise _not_found_ids([str(target.id)]) from exc
    return [target.id for target in targets]


async def trash_files(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_ids: Sequence[uuid.UUID],
) -> list[uuid.UUID]:
    """Move files to the trash, all or none, each as when it is trashed alone (editor role).

    A file in memory goes with its memory item, a file added to a page as an attachment.
    An imported file goes to the trash only with its page: it is not found here.
    """

    async def trash(target: Any) -> None:
        if target.item_id is not None:
            await memory.trash_item(session, principal, target.item_id)
        else:
            attachment, role = await storage.get_visible(
                session, principal, target.attachment_id, lock=True
            )
            await storage.trash(session, attachment, role)

    return await _each(
        await _targets(session, principal, project_id, file_ids, FileState.LIVE), trash
    )


async def restore_files(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_ids: Sequence[uuid.UUID],
) -> list[uuid.UUID]:
    """Take files out of the trash, all or none, each as when it is restored alone.

    An imported file comes back only with its page: it is not found here.
    """

    async def restore(target: Any) -> None:
        if target.item_id is not None:
            await memory.restore_item(session, principal, target.item_id)
        else:
            attachment, role = await storage.get_visible(
                session, principal, target.attachment_id, lock=True, in_trash=True
            )
            await storage.restore(session, attachment, role)

    return await _each(
        await _targets(session, principal, project_id, file_ids, FileState.TRASH), restore
    )


# --- Insert into a page -----------------------------------------------------


async def _credential_holds(session: AsyncSession, principal: Principal) -> bool:
    """Whether the caller's token or browser session still authenticates with the same
    restrictions (two-step verification, clearance, workspace). The account and the
    credential stay locked until the transaction ends, so a revocation or a change of them
    either came first and is seen, or waits."""
    await session.execute(
        select(User.id).where(User.id == principal.user_id).with_for_update(read=True)
    )
    if principal.token_id is not None:
        current = await principal_of_token(session, principal.token_id, lock=True)
    elif principal.session_id is not None:
        current = await principal_of_session(session, principal.session_id, lock=True)
    else:
        return await still_valid(session, principal)
    if current is None:
        return False
    if current.workspace_id is None and principal.workspace_id is not None:
        # Narrowed to one workspace after it was resolved: compare it narrowed the same way.
        current = dataclasses.replace(current, workspace_id=principal.workspace_id)
    return current == principal and await still_valid(session, principal)


async def insert_into_page(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    page_id: uuid.UUID,
) -> FileInsertOut:
    """Add a block showing a file at the end of a page of its project (editor of the page).

    The block is the one the editor writes (an image for the types shown inline, a file
    otherwise) and is written through the page's room, so people who have the page open
    receive it as an ordinary edit. The name is left out when the file is more
    confidential than the page: its readers may not read it.

    Everything is checked again under the room's lock, right before the change: the
    caller's credential and grants, their right to edit the page and the file as they are
    then, all locked until the change is committed. So a revocation, a move or a change
    of level made while the write waited is seen.
    """
    await _one(session, principal, project_id, file_id, FileState.LIVE)
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    if found.page.project_id != project_id:
        raise ApiError(404, "page.not_found", "Page not found")
    if found.page.kind not in DOCUMENT_KINDS:
        raise ApiError(409, "page.not_a_document", "Files are inserted into doc pages only")
    block_id = str(uuid.uuid4())

    async def insert(locked: AsyncSession, draft: Any) -> None:
        # In the transaction that stores the block, which reaches the room only once it is
        # committed: a failed store leaves nothing behind to be saved later unchecked.
        if not await _credential_holds(locked, principal):
            raise ApiError(401, "auth.required", "Not authenticated")
        await permissions.lock_membership(locked, principal, found.page.workspace_id)
        fresh = await pages.lock_for_content(locked, found)
        if fresh.page.project_id != project_id:
            raise ApiError(404, "page.not_found", "Page not found")
        pages.project_attachment_level(fresh.page, None)
        # A change of the file's level, project or trash also changes its attachment.
        await locked.execute(
            select(Attachment.id)
            .where(
                or_(
                    Attachment.id == file_id,
                    Attachment.id.in_(
                        select(MemoryFile.attachment_id).where(MemoryFile.item_id == file_id)
                    ),
                )
            )
            .with_for_update(read=True)
        )
        row = await _one(locked, principal, project_id, file_id, FileState.LIVE)
        image = row.content_type in INLINE_TYPES
        block = {
            "type": "blockContainer",
            "attrs": {"id": block_id},
            "content": [
                {
                    "type": "image" if image else "file",
                    "attrs": {
                        "url": f"/api/v1/attachments/{row.attachment_id}/content",
                        "name": row.name if row.level_rank <= fresh.page.level_rank else "",
                        "showPreview": image,
                    },
                }
            ],
        }
        document.append_content(draft, page_content([block]))

    try:
        version = await rooms.write(
            found.page.id,
            None,
            editor_id=found.access.user_id,
            agent_revision=session.info.get(pages.AgentRevision),
            draft_change=insert,
        )
    except DocumentTooLarge as exc:
        raise ApiError(413, "page.too_large", f"The page would be too large: {exc}") from exc
    except PageGone as exc:
        raise ApiError(404, "page.not_found", "Page not found") from exc
    return FileInsertOut(page_id=found.page.id, block_id=block_id, version=version)
