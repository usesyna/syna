"""Imports: analysis (dry run), confirmation, the background run, undo and the assets that
follow their pages.

Functions add and flush; the caller commits, except :func:`run_import`, which
owns its transactions.
"""

import asyncio
import logging
import posixpath
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from typing import IO, Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import case, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.auth.principal import Principal, principal_of_user
from syna.config import get_settings
from syna.databases import rows
from syna.databases import service as databases
from syna.databases.access import DatabaseAccess
from syna.databases.models import DatabaseRow
from syna.databases.properties import TITLE_ID, is_empty
from syna.db import SessionLocal, matches_ids
from syna.errors import ApiError
from syna.files.extract import detect
from syna.files.models import MemoryFile
from syna.imports import tables
from syna.imports.archive import ArchiveRejected, Limits, read_archive
from syna.imports.models import Import, ImportAsset, ImportState
from syna.imports.plan import ROOT_KEY, ImportFormat, Plan, PlannedPage, build_plan
from syna.memory.access import audience_size
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import PAGE_LINK_PREFIX, Json
from syna.pages.models import Page, PageKind
from syna.permissions import ProjectAccess, Role
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.workspaces.models import Project, Workspace
from syna.workspaces.service import ensure_level_exists
from syna.workspaces.settings import get_settings as workspace_settings

log = logging.getLogger(__name__)

# An import can be undone as a whole this long after it finished.
UNDO_WINDOW = timedelta(days=7)
# An analyzed import that nobody confirms is cancelled after this long.
ANALYZED_RETENTION = timedelta(days=7)
# A queued or running import that made no progress for this long is queued again.
STALE_RUN = timedelta(minutes=15)
_PROGRESS_EVERY = 25
_ROWS_AT_ONCE = 500
_REPORT_MAX_PAGES = 5000
ATTACHMENT_URL = "/api/v1/attachments/{id}/content"


def archive_limit_bytes() -> int:
    return get_settings().import_max_mb * 2**20


def _limits() -> Limits:
    settings = get_settings()
    return Limits(
        max_files=settings.import_max_files,
        max_unpacked_bytes=settings.import_max_unpacked_mb * 2**20,
    )


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "import.not_found", "Import not found")


def _conflict(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, code, detail, params=params)


def import_archive(
    source: IO[bytes] | bytes, *, archive_name: str, plan_format: ImportFormat | None = None
) -> Plan:
    """Read and analyze a Notion or Obsidian archive: what importing it would create.

    Raises ``ArchiveRejected`` when the archive cannot be imported at all.
    Blocking: call it in a thread.
    """
    limits = _limits()
    plan = build_plan(
        read_archive(source, limits),
        archive_name=archive_name,
        plan_format=plan_format,
        max_file_bytes=storage.upload_limit_bytes(),
    )
    if plan.stored_bytes > limits.max_unpacked_bytes:
        raise ArchiveRejected(
            "import.stored_too_large",
            "The files are linked from so many pages that importing them would store more "
            f"than {limits.max_unpacked_bytes // 2**20} MB: import it in smaller parts",
            limit_mb=limits.max_unpacked_bytes // 2**20,
        )
    return plan


async def _analyze(
    source: IO[bytes] | bytes, archive_name: str, plan_format: ImportFormat | None
) -> Plan:
    try:
        return await asyncio.to_thread(
            import_archive, source, archive_name=archive_name, plan_format=plan_format
        )
    except ArchiveRejected as exc:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, exc.code, exc.detail, params=exc.params
        ) from exc


# --- Target -----------------------------------------------------------------


async def _check_target(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    parent_page_id: uuid.UUID | None,
    level_rank: int | None,
    *,
    keep: int | None = None,
) -> int:
    """The level of the imported pages.

    ``level_rank`` when given; otherwise ``keep``, raised to the parent's level
    when the parent requires more; otherwise the parent's, or the project's at
    the root.
    """
    if parent_page_id is None:
        floor = None
        default = await session.scalar(
            select(Project.default_level_rank).where(Project.id == access.project_id)
        )
    else:
        found = await pages.find_page(session, principal, parent_page_id)
        if (
            found is None
            or found.page.project_id != access.project_id
            or found.page.trashed_at is not None
        ):
            raise ApiError(
                status.HTTP_404_NOT_FOUND,
                "import.parent_not_found",
                "Parent page not found in this project",
            )
        permissions.ensure_role(found.access, Role.EDITOR)
        if found.page.audience_id is not None:
            raise _conflict("page.private_files", "Project imports require a project page")
        if found.page.kind is not PageKind.DOC:
            raise _conflict("import.parent_not_doc", "Pages can only be imported under a doc page")
        floor = default = found.page.level_rank
    if level_rank is not None:
        level = level_rank
    elif keep is not None:
        level = keep if floor is None else max(keep, floor)
    else:
        level = default
    if floor is not None and level < floor:
        raise _conflict(
            "import.level_below_parent", "A page cannot be less confidential than its parent"
        )
    await ensure_level_exists(session, access.workspace_id, level)
    permissions.ensure_can_assign_level(access, level)
    return level


# --- Analysis and confirmation ----------------------------------------------


async def create_import(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    upload: UploadFile,
    *,
    plan_format: ImportFormat | None = None,
    parent_page_id: uuid.UUID | None = None,
    level_rank: int | None = None,
) -> Import:
    """Store an uploaded archive and analyze it (the dry run). Nothing is created yet."""
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    limit = archive_limit_bytes()
    if upload.size is not None and upload.size > limit:
        raise storage.too_large_error(limit)
    level = await _check_target(session, principal, access, parent_page_id, level_rank)
    name = storage.safe_file_name(upload.filename)
    plan = await _analyze(upload.file, name, plan_format)
    await upload.seek(0)
    archive = await storage.create_attachment(
        session,
        access,
        upload,
        file_name=name,
        content_type="application/zip",
        level_rank=level,
        purpose=AttachmentPurpose.IMPORT_ARCHIVE,
        limit_bytes=limit,
    )
    row = Import(
        workspace_id=access.workspace_id,
        project_id=project_id,
        created_by_id=principal.user_id,
        format=plan.format,
        file_name=name,
        size_bytes=archive.size_bytes,
        sha256=archive.sha256,
        archive_id=archive.id,
        parent_page_id=parent_page_id,
        level_rank=level,
        state=ImportState.ANALYZED,
        analysis=plan.summary(),
    )
    session.add(row)
    await session.flush()
    await _emit(session, row, "create", format=row.format, size_bytes=row.size_bytes)
    return row


async def _emit(session: AsyncSession, row: Import, verb: str, **metadata: Any) -> None:
    await events.emit(
        session,
        f"import.{verb}",
        workspace_id=row.workspace_id,
        target_type="import",
        target_id=row.id,
        metadata={"project_id": row.project_id, "level_rank": row.level_rank, **metadata},
    )


async def get_import(session: AsyncSession, principal: Principal, import_id: uuid.UUID) -> Import:
    """An import of the caller, while they can still edit its project at its level."""
    row = await session.scalar(
        select(Import).where(Import.id == import_id, Import.created_by_id == principal.user_id)
    )
    if row is None:
        raise _not_found()
    access = await permissions.get_project_access(session, principal, row.project_id)
    if access is None or row.level_rank > access.clearance_rank:
        raise _not_found()
    permissions.ensure_role(access, Role.EDITOR)
    return row


async def list_imports(
    session: AsyncSession, principal: Principal, access: ProjectAccess
) -> list[Import]:
    """The caller's imports in a project, at levels within their clearance, newest first."""
    rows = await session.scalars(
        select(Import)
        .where(
            Import.project_id == access.project_id,
            Import.created_by_id == principal.user_id,
            Import.level_rank <= access.clearance_rank,
        )
        .order_by(Import.created_at.desc(), Import.id)
        .limit(100)
    )
    return list(rows)


async def audience(session: AsyncSession, row: Import) -> int:
    """How many people will be able to read the imported pages."""
    return await audience_size(session, row.workspace_id, row.project_id, row.level_rank)


async def duplicates(session: AsyncSession, principal: Principal, row: Import) -> list[Import]:
    """Earlier imports of the same archive into the same project that were not undone.

    Only those the caller may open themselves (:func:`get_import`): their own,
    at a level within the clearance of the credential.
    """
    access = await permissions.get_project_access(session, principal, row.project_id)
    if access is None or not access.role.at_least(Role.EDITOR):
        return []
    rows = await session.scalars(
        select(Import)
        .where(
            Import.project_id == row.project_id,
            Import.created_by_id == principal.user_id,
            Import.level_rank <= access.clearance_rank,
            Import.sha256 == row.sha256,
            Import.id != row.id,
            Import.state.in_((ImportState.QUEUED, ImportState.RUNNING, ImportState.DONE)),
        )
        .order_by(Import.created_at.desc())
    )
    return list(rows)


async def visible_report(
    session: AsyncSession, principal: Principal, row: Import
) -> tuple[bool, dict[str, Any] | None]:
    """Whether the caller may see what the import found and created, and the report.

    Only a caller who can read, as they are now, every page the import created
    (those of the report, and the tree under its root page) sees the analysis,
    the report and the root page: counts, archive paths and page ids describe
    that content. The level of the import itself is checked when it is opened.
    The report lists the created pages that still exist.
    """
    created = [uuid.UUID(page["page_id"]) for page in (row.report or {}).get("created", [])]
    if not created and row.root_page_id is None:
        return True, row.report or None
    tree = select(Page.id).where(Page.id == row.root_page_id).cte("imported", recursive=True)
    tree = tree.union_all(select(Page.id).join(tree, Page.parent_id == tree.c.id))
    scope = permissions.access_scope_cte(principal)
    pages = await session.execute(
        select(Page.id, scope.c.project_id.is_not(None).label("readable"))
        .outerjoin(
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .where(or_(Page.id.in_(created), Page.id.in_(select(tree.c.id))))
    )
    existing = set()
    for page_id, readable in pages:
        if not readable:
            return False, None
        existing.add(str(page_id))
    if not row.report:
        return True, None
    listed = [page for page in row.report["created"] if page["page_id"] in existing]
    return True, {**row.report, "created": listed}


def undo_until(row: Import) -> datetime | None:
    if row.state is not ImportState.DONE or row.finished_at is None:
        return None
    deadline = row.finished_at + UNDO_WINDOW
    return deadline if deadline > datetime.now(UTC) else None


def _set_state(row: Import, state: ImportState) -> None:
    row.state = state
    row.state_changed_at = datetime.now(UTC)


_RUN_STATES = (ImportState.QUEUED, ImportState.RUNNING)


async def _lock(session: AsyncSession, row: Import) -> None:
    """Lock the import and read it again before a transition checks its state.

    Transitions wait for each other here, so each sees the outcome of the
    previous one: a cancelled import is never confirmed, a confirmed one never
    changes its target.
    """
    await session.refresh(row, with_for_update=True)


async def change_target(
    session: AsyncSession,
    principal: Principal,
    row: Import,
    changes: dict[str, Any],
) -> None:
    """Choose another parent page or level before confirming.

    Another parent never lowers the level: it is kept, or raised to the
    parent's. Only an explicit lower ``level_rank`` lowers it, for someone
    cleared for both levels, and the change is recorded with who gains access.
    """
    await _lock(session, row)
    if row.state is not ImportState.ANALYZED:
        raise _conflict(
            "import.target_locked", "Only an import that is not confirmed yet can change its target"
        )
    access = await permissions.require_project_access(
        session, principal, row.project_id, Role.EDITOR
    )
    await _lock_project(session, row.project_id)
    parent_page_id = changes.get("parent_page_id", row.parent_page_id)
    old = row.level_rank
    level = await _check_target(
        session, principal, access, parent_page_id, changes.get("level_rank"), keep=old
    )
    gained = 0
    if level < old:
        permissions.ensure_can_assign_level(access, old)
        gained = await audience_size(
            session, row.workspace_id, row.project_id, level
        ) - await audience_size(session, row.workspace_id, row.project_id, old)
    row.level_rank = level
    row.parent_page_id = parent_page_id
    if row.archive_id is not None:
        archive = await session.get(Attachment, row.archive_id)
        if archive is not None:
            archive.level_rank = level
    await session.flush()
    await _emit(
        session,
        row,
        "change_target",
        parent_page_id=parent_page_id,
        gained_access=gained,
        **{"from": old, "to": level},
    )


async def _lock_project(session: AsyncSession, project_id: uuid.UUID) -> None:
    """Hold off tree and level changes in the project until the transaction ends."""
    await session.execute(
        select(Project.id).where(Project.id == project_id).with_for_update(read=True)
    )


async def confirm(session: AsyncSession, principal: Principal, row: Import) -> None:
    """Start the import in the background; a failed one can be started again."""
    await _lock(session, row)
    if row.state not in (ImportState.ANALYZED, ImportState.FAILED):
        raise _conflict("import.already_started", "This import was already started")
    if row.archive_id is None:
        raise _conflict("import.archive_gone", "The uploaded archive is gone: upload it again")
    access = await permissions.require_project_access(
        session, principal, row.project_id, Role.EDITOR
    )
    await _lock_project(session, row.project_id)
    await _check_target(session, principal, access, row.parent_page_id, row.level_rank)
    _set_state(row, ImportState.QUEUED)
    row.error = None
    row.progress = {"step": "queued", "done": 0, "total": 0}
    await session.flush()
    await _enqueue(session, row.id)
    await _emit(session, row, "confirm")


async def _enqueue(session: AsyncSession, import_id: uuid.UUID) -> None:
    await jobs.enqueue(
        session, "imports.run", import_id=import_id, idempotency_key=f"imports.run:{import_id}"
    )


async def cancel(session: AsyncSession, row: Import) -> None:
    """Drop an import that was not run (or failed) together with its archive."""
    await _lock(session, row)
    if row.state not in (ImportState.ANALYZED, ImportState.FAILED):
        raise _conflict(
            "import.cannot_cancel", "Only an import that is not running or done can be cancelled"
        )
    await _drop_archive(session, row)
    _set_state(row, ImportState.CANCELLED)
    await session.flush()
    await _emit(session, row, "cancel")


async def _drop_archive(session: AsyncSession, row: Import) -> None:
    if row.archive_id is not None:
        await storage.purge_attachments(session, [row.archive_id])
        row.archive_id = None


async def undo(session: AsyncSession, principal: Principal, row: Import) -> list[uuid.UUID]:
    """Move everything the import created to the trash, as one restorable batch."""
    await _lock(session, row)
    if undo_until(row) is None:
        raise _conflict(
            "import.cannot_undo",
            f"Only an import that finished in the last {UNDO_WINDOW.days} days can be undone",
            days=UNDO_WINDOW.days,
        )
    found = (
        await pages.find_page(session, principal, row.root_page_id) if row.root_page_id else None
    )
    if found is None:
        raise _conflict(
            "import.pages_unreachable",
            "The pages of this import were removed or moved out of your reach",
        )
    permissions.ensure_role(found.access, Role.EDITOR)
    trashed = [] if found.page.trashed_at else await pages.trash_page(session, found)
    _set_state(row, ImportState.UNDONE)
    await session.flush()
    await _emit(session, row, "undo", pages=len(trashed))
    return trashed


# --- The run ----------------------------------------------------------------


class _ImportFailed(Exception):
    """Stops the run with a reason shown to the person."""


class _Stopped(Exception):
    """The import is no longer queued or running (cancelled meanwhile): the run keeps nothing."""


class _Bytes:
    def __init__(self, data: bytes) -> None:
        self._data = memoryview(data)
        self._pos = 0

    async def read(self, size: int = -1) -> bytes:
        end = len(self._data) if size < 0 else self._pos + size
        chunk = bytes(self._data[self._pos : end])
        self._pos += len(chunk)
        return chunk


async def _progress(import_id: uuid.UUID, step: str, done: int, total: int) -> None:
    """Record the progress in its own transaction, so that it is visible while the run lasts.

    Only while the import is queued or running: otherwise the run stops.
    """
    async with SessionLocal() as session:
        result = await session.execute(
            update(Import)
            .where(Import.id == import_id, Import.state.in_(_RUN_STATES))
            .values(
                state=ImportState.RUNNING,
                state_changed_at=func.now(),
                progress={"step": step, "done": done, "total": total},
            )
        )
        await session.commit()
    if result.rowcount == 0:
        raise _Stopped


async def _spool(attachment: Attachment) -> IO[bytes]:
    handle = tempfile.TemporaryFile()  # noqa: SIM115 - closed by the caller
    try:
        chunks = await get_storage().open(attachment.storage_key)
        async for chunk in chunks:
            await asyncio.to_thread(handle.write, chunk)
        await asyncio.to_thread(handle.seek, 0)
    except BaseException:
        handle.close()
        raise
    return handle


async def _store_content(
    session: AsyncSession,
    page_id: uuid.UUID,
    content: Json,
    editor_id: uuid.UUID,
    *,
    has_inserted_answer: bool = False,
) -> None:
    doc = document.load(None)
    document.replace_content(doc, content)
    text, snapshot = document.derive(doc)
    await pages.store_content(
        session,
        page_id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=editor_id,
        has_inserted_answer=has_inserted_answer,
    )


async def _create_table(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    row: Import,
    plan: Plan,
    planned: PlannedPage,
    parent_id: uuid.UUID,
    ids: dict[str, uuid.UUID],
) -> DatabaseAccess:
    """The database of an exported table with its rows, titles only: a relation waits for
    the rows of the other tables, and the values come with it (:func:`_fill_table`)."""
    found = await databases.create_database(
        session,
        principal,
        access,
        title=planned.title,
        parent_id=parent_id,
        level_rank=row.level_rank,
    )
    ids[planned.key] = found.id
    entries = plan.table_of[planned.key].rows
    for start in range(0, len(entries), _ROWS_AT_ONCE):
        batch = entries[start : start + _ROWS_AT_ONCE]
        created = await rows.create_rows(
            session,
            principal,
            found,
            [(entry.title, {}) for entry in batch],
            defer_mirror=True,
            keep_null_status=True,
        )
        ids.update(zip((entry.key for entry in batch), created, strict=True))
    return found


async def _fill_table(
    session: AsyncSession,
    principal: Principal,
    plan: Plan,
    table: tables.Table,
    found: DatabaseAccess,
    ids: dict[str, uuid.UUID],
) -> None:
    """The properties of an imported database and the values of its rows."""
    await databases.update_property(session, principal, found, TITLE_ID, name=table.title)
    props = []
    for column in table.columns:
        config: dict[str, Any] = {}
        if column.options:
            config["options"] = [{"name": name} for name in column.options]
        if column.target is not None:
            config["database_id"] = str(ids[column.target])
        props.append(
            await databases.add_property(
                session, principal, found, name=column.name, type=column.type, config=config
            )
        )
    workspace = await session.get_one(Workspace, found.page.workspace_id)
    zone = ZoneInfo(workspace_settings(workspace).time_zone)

    def row_id(notion_id: str) -> uuid.UUID | None:
        key = plan.row_key(notion_id)
        return ids.get(key) if key is not None else None

    for entry in table.rows:
        values = {}
        for prop, cell in zip(props, entry.cells, strict=True):
            value = tables.cell_value(prop, cell, row_id, zone)
            if not is_empty(value):
                values[prop.id] = value
        if values:
            await session.execute(
                update(DatabaseRow).where(DatabaseRow.id == ids[entry.key]).values(values=values)
            )


async def _execute(session: AsyncSession, row: Import, written: list[str]) -> None:
    if row.created_by_id is None:
        raise _ImportFailed("The person who started the import no longer has an account")
    principal = await principal_of_user(session, row.created_by_id)
    access = await permissions.require_project_access(
        session, principal, row.project_id, Role.EDITOR
    )
    await _check_target(session, principal, access, row.parent_page_id, row.level_rank)
    archive = await session.get(Attachment, row.archive_id) if row.archive_id else None
    if archive is None:
        raise _ImportFailed("The uploaded archive is gone: upload it again")
    try:
        handle = await _spool(archive)
    except BlobNotFound:
        raise _ImportFailed("The uploaded archive is gone: upload it again") from None
    try:
        await _progress(row.id, "reading", 0, 0)
        plan = await _analyze(handle, row.file_name, row.format)
        total = len(plan.pages) + 1
        await _progress(row.id, "pages", 0, total)
        root = await pages.create_page(
            session,
            principal,
            access,
            title=plan.root_title,
            kind=PageKind.DOC,
            icon=None,
            parent_id=row.parent_page_id,
            level_rank=row.level_rank,
        )
        ids: dict[str, uuid.UUID] = {}
        made: dict[str, DatabaseAccess] = {}
        for number, planned in enumerate(plan.pages, start=1):
            parent_id = ids[planned.parent] if planned.parent else root.id
            if planned.kind == "database":
                # Its rows come with it, in the order of the table.
                made[planned.key] = await _create_table(
                    session, principal, access, row, plan, planned, parent_id, ids
                )
            elif planned.kind != "row":
                page = await pages.create_page(
                    session,
                    principal,
                    access,
                    title=planned.title,
                    kind=PageKind.DOC,
                    icon=None,
                    parent_id=parent_id,
                    level_rank=row.level_rank,
                )
                ids[planned.key] = page.id
            if number % _PROGRESS_EVERY == 0:
                await _progress(row.id, "pages", number + 1, total)

        for key, found in made.items():
            await _fill_table(session, principal, plan, plan.table_of[key], found, ids)

        await _progress(row.id, "attachments", 0, len(plan.attachments))
        urls: dict[tuple[str, str], str] = {}
        for number, path in enumerate(plan.attachments, start=1):
            data = await asyncio.to_thread(plan.read, path)
            name = posixpath.basename(path)
            _, content_type = detect(data, name)
            # A copy per page: each follows the level, trash and purge of its own page.
            for page_key in plan.file_pages[path]:
                attachment = await storage.create_attachment(
                    session,
                    access,
                    _Bytes(data),
                    file_name=name,
                    content_type=content_type,
                    level_rank=row.level_rank,
                    purpose=AttachmentPurpose.IMPORT_ASSET,
                )
                written.append(attachment.storage_key)
                session.add(
                    ImportAsset(
                        import_id=row.id,
                        workspace_id=row.workspace_id,
                        page_id=root.id if page_key == ROOT_KEY else ids[page_key],
                        attachment_id=attachment.id,
                    )
                )
                urls[path, page_key] = ATTACHMENT_URL.format(id=attachment.id)
            if number % _PROGRESS_EVERY == 0:
                await _progress(row.id, "attachments", number, len(plan.attachments))
        await session.flush()

        await _progress(row.id, "content", 0, total)
        contents, root_content, degraded, marked_pages = plan.render(
            page_url=lambda key: f"{PAGE_LINK_PREFIX}{ids[key]}",
            file_url=lambda path, page_key: urls[path, page_key],
        )
        await _store_content(session, root.id, root_content, principal.user_id)
        written_pages = [
            page
            for page in plan.pages
            if page.kind != "database" and (page.kind != "row" or page.source or page.files)
        ]
        for number, planned in enumerate(written_pages, start=1):
            await _store_content(
                session,
                ids[planned.key],
                contents[planned.key],
                principal.user_id,
                has_inserted_answer=planned.key in marked_pages,
            )
            if number % _PROGRESS_EVERY == 0:
                await _progress(row.id, "content", number + 1, total)
    finally:
        handle.close()

    # The end of the run waits for a transition in progress and sees its outcome.
    await session.refresh(row, with_for_update=True)
    if row.state not in _RUN_STATES:
        raise _Stopped
    summary = plan.summary()
    titles = {page.key: page.title for page in plan.pages}
    parents = {page.key: page.parent for page in plan.pages}
    row.report = {
        **summary,
        "degraded": [issue.as_dict() for issue in degraded],
        "root_page_id": str(root.id),
        "created": [{"page_id": str(root.id), "title": plan.root_title, "parent_id": None}]
        + [
            {
                "page_id": str(ids[key]),
                "title": titles[key],
                "parent_id": str(ids[parents[key]] if parents[key] else root.id),
            }
            for key in list(ids)[:_REPORT_MAX_PAGES]
        ],
    }
    row.root_page_id = root.id
    row.progress = None
    row.error = None
    row.finished_at = datetime.now(UTC)
    _set_state(row, ImportState.DONE)
    await _drop_archive(session, row)
    await session.flush()
    await _emit(
        session,
        row,
        "complete",
        pages=summary["pages"],
        attachments=summary["attachments"],
        skipped=len(summary["skipped"]),
        degraded=len(degraded),
    )


async def _fail(import_id: uuid.UUID, reason: str) -> None:
    """Record why the run stopped, unless the import left the run meanwhile."""
    async with SessionLocal() as session:
        row = await session.get(Import, import_id)
        if row is None or not await permissions.lock_active_tenancy(
            session, row.workspace_id, row.project_id
        ):
            return
        row = await session.get(Import, import_id, with_for_update=True, populate_existing=True)
        if row is None or row.state not in _RUN_STATES:
            return
        _set_state(row, ImportState.FAILED)
        row.error = reason
        row.progress = None
        await session.flush()
        await _emit(session, row, "fail")
        await session.commit()


async def run_import(import_id: uuid.UUID) -> ImportState | None:
    """The background run: everything is created in one transaction, or nothing.

    Runs once at a time per import (an advisory lock); does nothing when the
    import is not queued or running, and stops without keeping anything when
    it is no longer (cancelled meanwhile). Returns the final state.
    """
    written: list[str] = []
    stopped = False
    async with SessionLocal() as session:
        row = await session.get(Import, import_id)
        if row is None or row.state not in _RUN_STATES:
            return None
        lock = func.pg_try_advisory_xact_lock(func.hashtextextended(f"imports.run:{row.id}", 0))
        if not await session.scalar(select(lock)):
            return None
        if not await permissions.lock_active_tenancy(
            session, row.workspace_id, row.project_id, write_project=True
        ):
            return None
        try:
            await _execute(session, row, written)
            await session.commit()
            return ImportState.DONE
        except Exception as exc:
            await session.rollback()
            if isinstance(exc, _Stopped):
                stopped, reason = True, ""
            elif isinstance(exc, _ImportFailed):
                reason = str(exc)
            elif isinstance(exc, HTTPException):
                reason = f"The import stopped: {exc.detail}"
            else:
                log.exception("Import %s failed", import_id)
                reason = "An unexpected error stopped the import; nothing was created"
    for key in written:
        await get_storage().delete(key)
    if stopped:
        return None
    await _fail(import_id, reason)
    return ImportState.FAILED


async def sweep(session: AsyncSession) -> int:
    """Queue again the runs that stalled; cancel analyses nobody confirmed."""
    now = datetime.now(UTC)
    stale = list(
        await session.scalars(
            select(Import.id)
            .where(
                Import.state.in_(_RUN_STATES),
                Import.state_changed_at < now - STALE_RUN,
                permissions.active_project(Import.project_id),
            )
            .limit(100)
        )
    )
    for import_id in stale:
        await _enqueue(session, import_id)
    abandoned = list(
        await session.scalars(
            select(Import)
            .where(
                Import.state == ImportState.ANALYZED,
                Import.state_changed_at < now - ANALYZED_RETENTION,
                permissions.active_project(Import.project_id),
            )
            .limit(100)
            .with_for_update(skip_locked=True)
        )
    )
    for row in abandoned:
        await cancel(session, row)
    return len(stale) + len(abandoned)


async def _resume_imports(session: AsyncSession, event: events.Event) -> None:
    pending = select(Import.id).where(
        Import.workspace_id == event.workspace_id,
        Import.state.in_(_RUN_STATES),
        permissions.active_project(Import.project_id),
    )
    if event.action == "project.restore":
        pending = pending.where(Import.project_id == event.target_id)
    for import_id in await session.scalars(pending):
        await _enqueue(session, import_id)


events.subscribe(_resume_imports, actions=("workspace.restore", "project.restore"))


# --- Imported attachments follow their pages ---------------------------------


# Whom a file is for, when it follows its page. One of an import of files stays for who reads it:
# rows and pages that show it decide that together (``databases.row_access``). One that is in the
# memory too is read as its item says.
_READERS_OF_FILE = case(
    (
        or_(
            ImportAsset.atlassian_import_id.is_(None),
            exists().where(MemoryFile.attachment_id == Attachment.id),
        ),
        Attachment.audience_id,
    ),
    else_=Page.audience_id,
)


async def settle_files(
    session: AsyncSession, atlassian_import_id: uuid.UUID, project_id: uuid.UUID
) -> int:
    """Put the files an import brought in a project where their pages are, if one is not: at
    least as confidential, for the same people. Returns how many were not."""
    settled = await session.scalars(
        update(Attachment)
        .where(
            Attachment.id == ImportAsset.attachment_id,
            ImportAsset.page_id == Page.id,
            ImportAsset.atlassian_import_id == atlassian_import_id,
            or_(Page.project_id == project_id, Attachment.project_id == project_id),
            or_(
                Attachment.level_rank < Page.level_rank,
                Attachment.project_id != Page.project_id,
                Attachment.trashed_at.is_distinct_from(Page.trashed_at),
                Attachment.audience_id.is_distinct_from(_READERS_OF_FILE),
            ),
        )
        .values(
            level_rank=func.greatest(Attachment.level_rank, Page.level_rank),
            project_id=Page.project_id,
            trashed_at=Page.trashed_at,
            audience_id=_READERS_OF_FILE,
        )
        .returning(Attachment.id)
        .execution_options(synchronize_session=False)
    )
    return len(settled.all())


async def _follow_pages(session: AsyncSession, event: events.Event) -> None:
    """Keep the attachments an import stored at the project, level and trash state of their page,
    and those of another product for the people it is kept for."""
    if event.workspace_id is None:
        return
    if event.action == "page.purge":
        orphans = list(
            await session.scalars(
                select(ImportAsset.attachment_id).where(
                    ImportAsset.workspace_id == event.workspace_id,
                    ImportAsset.page_id.is_(None),
                )
            )
        )
        await storage.purge_attachments(session, orphans)
        return
    conditions = [
        Attachment.id == ImportAsset.attachment_id,
        ImportAsset.page_id == Page.id,
        ImportAsset.workspace_id == event.workspace_id,
        or_(
            Attachment.level_rank != Page.level_rank,
            Attachment.project_id != Page.project_id,
            Attachment.trashed_at.is_distinct_from(Page.trashed_at),
            Attachment.audience_id.is_distinct_from(_READERS_OF_FILE),
        ),
    ]
    page_ids = event.payload.get("page_ids")
    pages_of_event = (
        [matches_ids(Page.id, [uuid.UUID(str(page_id)) for page_id in page_ids])]
        if page_ids is not None
        else []
    )
    conditions.extend(pages_of_event)
    lowered_from = event.metadata.get("from")
    lowering = (
        event.action == "page.change_level"
        and lowered_from is not None
        and event.metadata.get("to", lowered_from) < lowered_from
    )
    # A file above its page's level has that level on its own (a move carried it at it): it
    # is kept as its floor, so that no later change of the page takes the file below it,
    # also once a raise brought the page up to the file.
    await session.execute(
        update(ImportAsset)
        .where(
            ImportAsset.attachment_id == Attachment.id,
            ImportAsset.page_id == Page.id,
            ImportAsset.workspace_id == event.workspace_id,
            *pages_of_event,
            Attachment.level_rank > (lowered_from if lowering else Page.level_rank),
            or_(ImportAsset.level_floor.is_(None), ImportAsset.level_floor < Attachment.level_rank),
        )
        .values(level_floor=Attachment.level_rank)
        .execution_options(synchronize_session=False)
    )
    # Raising, moving, trashing or restoring the page never takes a file down. Lowering it
    # takes a file down to the page's new level, never below the file's floor.
    level = (
        func.greatest(Page.level_rank, ImportAsset.level_floor)
        if lowering
        else func.greatest(Attachment.level_rank, Page.level_rank)
    )
    await session.execute(
        update(Attachment)
        .where(*conditions)
        .values(
            level_rank=level,
            project_id=Page.project_id,
            trashed_at=Page.trashed_at,
            audience_id=_READERS_OF_FILE,
        )
        .execution_options(synchronize_session=False)
    )


events.subscribe(
    _follow_pages,
    actions=(
        "page.change_level",
        "page.change_privacy",
        "page.move",
        "page.trash",
        "page.restore",
        "page.purge",
    ),
)
