"""Workspace exports: request, build in the worker, download once ready, expire.

Functions flush; the caller commits, except the build, which records its own
progress so that the requester can follow it.
"""

import dataclasses
import json
import posixpath
import tempfile
import uuid
import zipfile
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import IO, Any

from fastapi import status
from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, permissions
from syna.audiences.models import AudienceMember
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.auth.principal import principal_of_session, principal_of_user
from syna.config import get_settings
from syna.databases import csvio
from syna.databases.access import get_database
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.exports.models import Export, ExportStatus
from syna.files.models import MemoryFile
from syna.html_pages import document as html_document
from syna.memory import access
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind
from syna.pages import document, reading
from syna.pages.markdown import mark_inserted_answer, page_content_to_markdown
from syna.pages.models import ContentDependency, Page, PageKind
from syna.pages.service import visible_pages
from syna.permissions import Principal, Role
from syna.storage.backend import CHUNK_SIZE, BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.storage.service import safe_file_name
from syna.whiteboards import document as board_document
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.service import visible_whiteboards
from syna.workspaces import people as people_of
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, Workspace, WorkspaceMember

FORMAT_VERSION = 1
BUILD_TASK = "exports.build"
# A build that has not moved for this long is queued again by the sweeper.
STALE_BUILD = timedelta(minutes=30)
_BATCH = 200
_NAME_LENGTH = 100
# Exports being prepared for one person at a time, across workspaces.
MAX_UNFINISHED_PER_PERSON = 2
# The files of exports in the blob store; nothing else is kept there.
EXPORTS_FOLDER = "exports/"
# Always the same, whatever the workspace holds: whether anything was left out is
# itself something the requester may not know.
ACCESS_NOTE = (
    "This export holds what the person who requested it could read when it was prepared: "
    "content above their confidentiality level, in private projects they are not part of "
    "or in private conversations they are not in is never included."
)


class ExportTooLarge(Exception):
    def __init__(self, message: str | None = None) -> None:
        super().__init__(message)
        self.message = message


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "export.not_found", "Export not found")


def storage_key(export_id: uuid.UUID) -> str:
    return f"{EXPORTS_FOLDER}{export_id.hex}"


def lifetime() -> timedelta:
    return timedelta(hours=get_settings().export_retention_hours)


def limit_bytes() -> int:
    return get_settings().export_max_mb * 2**20


# --- Requests ---------------------------------------------------------------


async def ensure_can_export(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> None:
    """Workspace owners and admins export a workspace; project admins a project; where the
    workspace lets them (``Action.EXPORT``)."""
    if project_id is None:
        workspace = await permissions.require_workspace_access(
            session, principal, workspace_id, Role.ADMIN
        )
        await permissions.ensure_may(session, workspace, permissions.Action.EXPORT)
        return
    project = await permissions.require_project_access(session, principal, project_id, Role.ADMIN)
    if project.workspace_id != workspace_id:
        raise ApiError(status.HTTP_404_NOT_FOUND, "project.not_found", "Project not found")
    await permissions.ensure_may(session, project, permissions.Action.EXPORT)


async def request_export(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> Export:
    await ensure_can_export(session, principal, workspace_id, project_id)
    # Serialize requests by person while allowing mirrors to reference the author.
    await session.execute(
        select(User.id).where(User.id == principal.user_id).with_for_update(key_share=True)
    )
    running = await session.scalar(
        select(Export.id).where(
            Export.workspace_id == workspace_id,
            Export.requested_by_id == principal.user_id,
            Export.project_id.is_(None) if project_id is None else Export.project_id == project_id,
            Export.status.in_((ExportStatus.QUEUED, ExportStatus.RUNNING)),
        )
    )
    if running is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.in_progress",
            "An export of this workspace is already being prepared for you",
            params={"export_id": running},
        )
    unfinished = await session.scalar(
        select(func.count()).where(
            Export.requested_by_id == principal.user_id,
            Export.status.in_((ExportStatus.QUEUED, ExportStatus.RUNNING)),
        )
    )
    if unfinished >= MAX_UNFINISHED_PER_PERSON:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.too_many",
            f"{MAX_UNFINISHED_PER_PERSON} exports are already being prepared for you: wait "
            "until one is ready",
            params={"limit": MAX_UNFINISHED_PER_PERSON},
        )
    await _ensure_room_to_keep(session, principal, workspace_id)
    export = Export(
        workspace_id=workspace_id,
        project_id=project_id,
        requested_by_id=principal.user_id,
        two_step_verified=principal.two_step_verified,
    )
    session.add(export)
    await session.flush()
    await jobs.enqueue(
        session, BUILD_TASK, export_id=export.id, idempotency_key=f"{BUILD_TASK}:{export.id}"
    )
    await events.emit(
        session,
        "export.request",
        workspace_id=workspace_id,
        target_type="export",
        target_id=export.id,
        metadata={"project_id": project_id},
    )
    return export


def _kept() -> ColumnElement[bool]:
    """Exports that hold, or will hold, a file: being prepared, or ready and not expired."""
    return or_(
        Export.status.in_((ExportStatus.QUEUED, ExportStatus.RUNNING)),
        and_(
            Export.status == ExportStatus.READY,
            Export.expires_at > func.now(),
            Export.contents.contains({"source_projects_recorded": True}),
        ),
    )


async def _ensure_room_to_keep(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> None:
    """Exports kept for download are limited per person and per workspace (the settings
    ``SYNA_EXPORT_MAX_READY_PER_PERSON`` and ``SYNA_EXPORT_MAX_READY_PER_WORKSPACE``)."""
    settings = get_settings()
    mine = await session.scalar(
        select(func.count()).where(Export.requested_by_id == principal.user_id, _kept())
    )
    limit = settings.export_max_ready_per_person
    if mine >= limit:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.too_many_ready",
            f"You already have {limit} exports ready to download or being prepared: wait "
            "until one expires",
            params={"limit": limit},
        )
    # Requests of several people in one workspace: the count holds under concurrency.
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(key_share=True)
    )
    held = await session.scalar(
        select(func.count()).where(Export.workspace_id == workspace_id, _kept())
    )
    limit = settings.export_max_ready_per_workspace
    if held >= limit:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.workspace_too_many_ready",
            f"This workspace already has {limit} exports ready to download or being "
            "prepared: wait until one expires",
            params={"limit": limit},
        )


async def list_exports(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[tuple[Export, bool]]:
    """The caller's own exports of a workspace, newest first, and whether each can be
    downloaded by them now (:func:`still_covered`)."""
    rows = await session.scalars(
        select(Export)
        .where(Export.workspace_id == workspace_id, Export.requested_by_id == principal.user_id)
        .order_by(Export.created_at.desc(), Export.id)
    )
    trashed = {
        str(project_id)
        for project_id in await session.scalars(
            select(Project.id).where(
                Project.workspace_id == workspace_id, Project.trashed_at.is_not(None)
            )
        )
    }
    return [
        (
            export,
            export.status is ExportStatus.READY and await still_covered(session, principal, export),
        )
        for export in rows
        if (
            export.status != ExportStatus.READY
            or (export.contents or {}).get("source_projects_recorded")
        )
        and str(export.project_id) not in trashed
        and not trashed.intersection((export.contents or {}).get("project_ids", ()))
    ]


async def get_own(session: AsyncSession, principal: Principal, export_id: uuid.UUID) -> Export:
    """An export of the caller that they may still see; any other answers 404 alike.

    They must still be allowed to export its workspace or project, and a ready
    export must hold nothing they no longer reach (:func:`still_covered`).
    """
    export = await session.scalar(
        select(Export).where(Export.id == export_id, Export.requested_by_id == principal.user_id)
    )
    if export is None:
        raise _not_found()
    try:
        await ensure_can_export(session, principal, export.workspace_id, export.project_id)
    except ApiError as exc:
        raise _not_found() from exc
    captured = [uuid.UUID(value) for value in (export.contents or {}).get("project_ids", ())]
    if captured and await session.scalar(
        select(Project.id).where(Project.id.in_(captured), Project.trashed_at.is_not(None)).limit(1)
    ):
        raise _not_found()
    if export.status is ExportStatus.READY and not await still_covered(session, principal, export):
        raise _not_found()
    return export


async def still_covered(session: AsyncSession, principal: Principal, export: Export) -> bool:
    """Whether the principal still reads everything the file of the export holds.

    Every project it lists, at the highest level in it, and every private
    audience whose content is in it. An export built before this was recorded
    is not covered.
    """
    contents = export.contents
    if not contents or not contents.get("source_projects_recorded"):
        return False
    clearances = {
        access_row.project_id: access_row.clearance_rank
        for access_row in await permissions.list_project_access(
            session, principal, workspace_id=export.workspace_id
        )
    }
    project_ids = {uuid.UUID(value) for value in contents["project_ids"]}
    if not project_ids <= clearances.keys():
        return False
    level = contents["level_rank"]
    if level is not None and any(clearances[project] < level for project in project_ids):
        return False
    if await session.scalar(
        select(AuditEvent.id)
        .where(
            AuditEvent.workspace_id == export.workspace_id,
            AuditEvent.created_at >= export.created_at,
            AuditEvent.action == "project.merged_into",
            AuditEvent.target_id.in_(contents["project_ids"]),
            AuditEvent.details.has_key("target_workspace_id"),
        )
        .limit(1)
    ):
        # Restoring the empty project must not restore old download grants.
        return False
    if "page_ids" in contents:
        # Recheck the actual rows: pages and facts can gain a private audience after packing.
        for ids, stmt, column in (
            (contents["page_ids"], visible_pages(principal), Page.id),
            (contents["item_ids"], access.readable_items(principal), MemoryItem.id),
        ):
            for start in range(0, len(ids), _BATCH):
                batch = [uuid.UUID(value) for value in ids[start : start + _BATCH]]
                present = await session.scalars(
                    stmt.with_only_columns(column).where(column.in_(batch))
                )
                if set(batch) != set(present):
                    return False
    elif await session.scalar(
        select(AuditEvent.id)
        .where(
            AuditEvent.workspace_id == export.workspace_id,
            AuditEvent.action == "page.change_privacy",
        )
        .limit(1)
    ):
        return False
    from syna.ask.provenance import readable_by_id

    inputs = {uuid.UUID(value) for value in contents.get("source_ids", [])}
    if inputs and set(await readable_by_id(session, principal, inputs)) != inputs:
        return False
    audience_ids = {uuid.UUID(value) for value in contents["audience_ids"]}
    if audience_ids:
        reached = set(
            await session.scalars(
                permissions.audiences_reached(principal).where(
                    AudienceMember.audience_id.in_(audience_ids)
                )
            )
        )
        if not audience_ids <= reached:
            return False
    return True


async def open_download(
    session: AsyncSession, principal: Principal, export: Export
) -> AsyncGenerator[bytes]:
    """The content of a ready export, found with :func:`get_own`.

    Records the download in the audit log; the caller commits before streaming.
    """
    expired = export.expires_at is not None and export.expires_at <= datetime.now(UTC)
    if export.status is ExportStatus.EXPIRED or (export.status is ExportStatus.READY and expired):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.expired",
            "This export is no longer available: request a new one",
        )
    if export.status is not ExportStatus.READY or export.storage_key is None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "export.not_ready", "This export is not ready to download"
        )
    try:
        stream = await get_storage().open(export.storage_key)
    except BlobNotFound as exc:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "export.expired",
            "The file of this export is no longer available: request a new one",
        ) from exc
    export.downloaded_at = func.now()
    await session.flush()
    await events.emit(
        session,
        "export.download",
        workspace_id=export.workspace_id,
        target_type="export",
        target_id=export.id,
        metadata={"project_id": export.project_id, "size_bytes": export.size_bytes},
    )
    return stream


async def checked_chunks(
    principal: Principal, export_id: uuid.UUID, stream: AsyncGenerator[bytes]
) -> AsyncIterator[bytes]:
    """Abort the response and close the archive when the download loses access."""

    async def allowed() -> bool:
        async with SessionLocal() as session:
            assert principal.session_id is not None
            current = await principal_of_session(session, principal.session_id)
            if current is None:
                return False
            try:
                export = await get_own(session, current, export_id)
            except ApiError:
                return False
            return (
                export.status is ExportStatus.READY
                and export.storage_key is not None
                and (export.expires_at is None or export.expires_at > datetime.now(UTC))
            )

    async with aclosing(stream):
        while True:
            if not await allowed():
                raise PermissionError("Export download access was withdrawn")
            try:
                chunk = await anext(stream)
            except StopAsyncIteration:
                return
            if not await allowed():
                raise PermissionError("Export download access was withdrawn")
            yield chunk


async def file_name(session: AsyncSession, export: Export) -> str:
    workspace = await session.get_one(Workspace, export.workspace_id)
    name = f"syna-export-{workspace.slug}"
    if export.project_id is not None:
        project = await session.get_one(Project, export.project_id)
        name += f"-{project.slug}"
    return f"{name}-{export.created_at:%Y%m%d-%H%M}.zip"


# --- Expiry and sweeping ----------------------------------------------------


async def expire(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Remove the files of the exports whose time is over. The caller commits."""
    rows = (
        await session.execute(
            select(Export.id, Export.storage_key)
            .where(
                Export.status == ExportStatus.READY,
                or_(
                    Export.expires_at <= (now or datetime.now(UTC)),
                    ~func.coalesce(
                        Export.contents.contains({"source_projects_recorded": True}), False
                    ),
                ),
            )
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    ).all()
    storage = get_storage()
    for export_id, storage_key in rows:
        if storage_key:
            await storage.delete(storage_key)
        await session.execute(
            update(Export)
            .where(Export.id == export_id)
            .values(status=ExportStatus.EXPIRED, storage_key=None, counts={}, size_bytes=None)
        )
    await _remove_orphans()
    return len(rows)


async def _remove_orphans() -> None:
    """Remove the files of the exports folder that no export may still serve.

    A file is kept while its export is being prepared or ready. The keys are
    listed before the exports are read, so a file written meanwhile belongs to
    an export already there. Only keys of the blob store are removed: a link is
    removed as a link, never what it points to.
    """
    storage = get_storage()
    keys = [key async for key in storage.list_keys() if key.startswith(EXPORTS_FOLDER)]
    if not keys:
        return
    async with SessionLocal() as session:
        live = set(
            await session.scalars(
                select(Export.id).where(
                    Export.status.in_(
                        (ExportStatus.QUEUED, ExportStatus.RUNNING, ExportStatus.READY)
                    )
                )
            )
        )
    kept = {storage_key(export_id) for export_id in live}
    for key in keys:
        if key not in kept:
            await storage.delete(key)


async def stale_builds(session: AsyncSession) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(Export.id).where(
            Export.status.in_((ExportStatus.QUEUED, ExportStatus.RUNNING)),
            Export.updated_at < datetime.now(UTC) - STALE_BUILD,
            permissions.active_tenancy(Export.workspace_id, Export.project_id),
        )
    )
    return list(rows)


async def requeue(session: AsyncSession, export_ids: list[uuid.UUID]) -> None:
    for export_id in export_ids:
        await jobs.enqueue(
            session, BUILD_TASK, export_id=export_id, idempotency_key=f"{BUILD_TASK}:{export_id}"
        )


async def _resume(session: AsyncSession, event: events.Event) -> None:
    pending = select(Export.id).where(
        Export.workspace_id == event.workspace_id,
        Export.status.in_((ExportStatus.QUEUED, ExportStatus.RUNNING)),
        permissions.active_tenancy(Export.workspace_id, Export.project_id),
    )
    if event.action == "project.restore":
        pending = pending.where(Export.project_id == event.target_id)
    await requeue(session, list(await session.scalars(pending)))


events.subscribe(_resume, actions=("workspace.restore", "project.restore"))


# --- The archive ------------------------------------------------------------


class _Zip:
    """A zip written to a temporary file, refusing to grow past the size limit."""

    def __init__(self, file: IO[bytes], limit: int) -> None:
        self.limit = limit
        self.size = 0
        self.file = file
        self.zip = zipfile.ZipFile(self.file, "w", compression=zipfile.ZIP_DEFLATED)

    def count(self, size: int) -> None:
        self.size += size
        if self.size > self.limit:
            raise ExportTooLarge

    def text(self, name: str, content: str) -> None:
        data = content.encode()
        self.count(len(data))
        self.zip.writestr(name, data)

    def open(self, name: str) -> IO[bytes]:
        return self.zip.open(name, "w", force_zip64=True)

    def finish(self) -> int:
        self.zip.close()
        self.file.seek(0, 2)
        size = self.file.tell()
        self.file.seek(0)
        return size

    async def chunks(self) -> AsyncIterator[bytes]:
        while chunk := self.file.read(CHUNK_SIZE):
            yield chunk

    def discard(self) -> None:
        self.zip.close()


def _json_line(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, default=str) + "\n").encode()


def _front_matter(fields: dict[str, Any]) -> str:
    # JSON values are valid YAML, and safe whatever the title holds.
    lines = [
        f"{name}: {json.dumps(value, ensure_ascii=False, default=str)}"
        for name, value in fields.items()
    ]
    return "---\n" + "\n".join(lines) + "\n---\n\n"


@dataclass
class _Content:
    """What the requester can read, gathered before anything is written."""

    principal: Principal
    workspace: Workspace
    project_id: uuid.UUID | None
    levels: dict[int, str]
    projects: dict[uuid.UUID, Project]
    people: dict[uuid.UUID, str]
    items: dict[uuid.UUID, str | None] = field(default_factory=dict)
    pages: list[Page] = field(default_factory=list)
    paths: dict[uuid.UUID, str] = field(default_factory=dict)
    mirrors: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    whiteboards: list[Whiteboard] = field(default_factory=list)
    board_paths: dict[uuid.UUID, str] = field(default_factory=dict)
    # The memory mirror of a whiteboard, to its whiteboard.
    board_mirrors: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    # Of the memory items written: their levels, and the private audiences they belong to.
    source_projects: set[uuid.UUID] = field(default_factory=set)
    item_levels: set[int] = field(default_factory=set)
    audience_ids: set[uuid.UUID] = field(default_factory=set)


async def _gather(session: AsyncSession, principal: Principal, export: Export) -> _Content:
    workspace = await session.get_one(Workspace, export.workspace_id)
    levels = {
        level.rank: level.name for level in await workspaces.list_levels(session, workspace.id)
    }
    reachable = [
        access_row.project_id
        for access_row in await permissions.list_project_access(
            session, principal, workspace_id=workspace.id
        )
        if export.project_id is None or access_row.project_id == export.project_id
    ]
    projects = {
        project.id: project
        for project in await session.scalars(
            select(Project).where(Project.id.in_(reachable)).order_by(Project.name, Project.id)
        )
    }
    known = await people_of.seen(session, principal, workspace.id)
    people = {
        row.id: row.name
        for row in await session.execute(
            select(User.id, User.name)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == workspace.id,
                people_of.among(User.id, known),
            )
        )
    }
    content = _Content(principal, workspace, export.project_id, levels, projects, people)
    items = access.readable_items(
        principal, workspace_id=workspace.id, project_id=export.project_id
    ).where(MemoryItem.kind != MemoryKind.PAGE)
    for row in await session.execute(
        select(MemoryItem.id, MemoryItem.title).where(
            MemoryItem.id.in_(items.with_only_columns(MemoryItem.id))
        )
    ):
        content.items[row.id] = row.title
    rows = await session.execute(
        visible_pages(principal, project_id=export.project_id)
        .where(Page.workspace_id == workspace.id, Page.trashed_at.is_(None))
        .order_by(Page.position, Page.created_at, Page.id)
    )
    content.pages = [row.Page for row in rows]
    _place_pages(content)
    content.mirrors = await _mirrors(session, [page.id for page in content.pages])
    boards = await session.execute(
        visible_whiteboards(principal, project_id=export.project_id)
        .where(Whiteboard.workspace_id == workspace.id, Whiteboard.trashed_at.is_(None))
        .order_by(Whiteboard.title, Whiteboard.id)
    )
    content.whiteboards = [row.Whiteboard for row in boards]
    taken: set[str] = set()
    for board in content.whiteboards:
        # A whiteboard kept under a page stays with it, where its sub-pages are.
        parent = content.paths.get(board.parent_page_id) if board.parent_page_id else None
        folder = (
            parent.removesuffix(".md")
            if parent
            else f"whiteboards/{content.projects[board.project_id].slug}"
        )
        content.board_paths[board.id] = f"{folder}/{_unique(board.title, taken, folder)}.json"
    content.board_mirrors = await _mirrors(session, [board.id for board in content.whiteboards])
    return content


async def _mirrors(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """The memory mirrors of pages or whiteboards, to what they mirror."""
    rows = await session.execute(
        select(MemoryItem.id, MemoryItem.external_id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.external_id.in_([str(mirrored) for mirrored in ids]),
        )
    )
    return {row.id: uuid.UUID(row.external_id) for row in rows}


def _unique(title: str, taken: set[str], folder: str) -> str:
    """A file name for a title, not yet used in its folder."""
    stem = safe_file_name(title or "Untitled")[:_NAME_LENGTH].strip() or "Untitled"
    name, counter = stem, 1
    while f"{folder}/{name}".lower() in taken:
        counter += 1
        name = f"{stem} ({counter})"
    taken.add(f"{folder}/{name}".lower())
    return name


def _place_pages(content: _Content) -> None:
    """A file per page in the tree of its project: ``pages/<project>/<parent>/<title>.md``."""
    by_parent: dict[uuid.UUID | None, list[Page]] = {}
    ids = {page.id for page in content.pages}
    for page in content.pages:
        parent = page.parent_id if page.parent_id in ids else None
        by_parent.setdefault(parent, []).append(page)
    pending: list[tuple[uuid.UUID | None, str | None]] = [(None, None)]
    while pending:
        parent_id, folder = pending.pop()
        taken: set[str] = set()
        for page in by_parent.get(parent_id, []):
            base = folder or f"pages/{content.projects[page.project_id].slug}"
            name = _unique(page.title, taken, base)
            content.paths[page.id] = f"{base}/{name}.md"
            pending.append((page.id, f"{base}/{name}"))


def _link(text: str, href: str) -> dict[str, Any]:
    return {"type": "text", "text": text, "marks": [{"type": "link", "attrs": {"href": href}}]}


def _embed(content: _Content, page: Page, node: dict[str, Any]) -> dict[str, Any] | None:
    """The line written for a whiteboard or a database shown in a page: a link to its file.

    The title is written only for what the export holds, which is what the requester reads.
    """
    board = node.get("type") == document.WHITEBOARD_BLOCK
    attribute = document.WHITEBOARD_ATTRIBUTE if board else document.DATABASE_ATTRIBUTE
    try:
        target = uuid.UUID(str((node.get("attrs") or {}).get(attribute)))
    except ValueError:
        target = None
    paths = content.board_paths if board else content.paths
    if target not in paths:
        return None
    titles = content.whiteboards if board else content.pages
    title = next((entry.title for entry in titles if entry.id == target), "")
    here = posixpath.dirname(content.paths[page.id])
    link = _link(
        title or ("Whiteboard" if board else "Untitled"), posixpath.relpath(paths[target], here)
    )
    return {"type": "paragraph", "content": [link]}


def _without_generated(node):
    if isinstance(node, list):
        return [kept for child in node if (kept := _without_generated(child)) is not None]
    if not isinstance(node, dict) or "content" not in node:
        return node
    children = node["content"]
    if node.get("type") == "blockContainer" and any(
        child.get("type") == document.LIVING_BLOCK for child in children
    ):
        return None
    return {**node, "content": _without_generated(children)}


def _rewrite(content: _Content, page: Page, node: Any) -> Any:
    """The snapshot with citations, mentions and embedded whiteboards and databases turned
    into links to what the export holds."""
    if isinstance(node, list):
        return [kept for child in node if (kept := _rewrite(content, page, child)) is not None]
    if not isinstance(node, dict):
        return node
    kind = node.get("type")
    if kind in (document.WHITEBOARD_BLOCK, document.DATABASE_VIEW_BLOCK):
        return _embed(content, page, node)
    if kind in (document.MEMORY_CITATION, document.PAGE_MENTION):
        attribute = (
            document.CITATION_ATTRIBUTE
            if kind == document.MEMORY_CITATION
            else document.MENTION_ATTRIBUTE
        )
        try:
            target = uuid.UUID(str((node.get("attrs") or {}).get(attribute)))
        except ValueError:
            target = None
        here = posixpath.dirname(content.paths[page.id])
        if kind == document.MEMORY_CITATION and target in content.items:
            return _link(content.items[target] or "source", f"memory:{target}")
        page_id = content.mirrors.get(target, target) if target else None
        if page_id in content.paths:
            title = next((p.title for p in content.pages if p.id == page_id), "") or "Untitled"
            return _link(title, posixpath.relpath(content.paths[page_id], here))
        board_id = content.board_mirrors.get(target) if target else None
        if board_id in content.board_paths:
            title = next((b.title for b in content.whiteboards if b.id == board_id), "")
            return _link(
                title or "Whiteboard", posixpath.relpath(content.board_paths[board_id], here)
            )
        return None
    rewritten = dict(node)
    if "content" in node:
        rewritten["content"] = _rewrite(content, page, node["content"])
    return rewritten


async def _write_rows(session: AsyncSession, content: _Content, archive: _Zip, page: Page) -> str:
    """The rows of a database the requester can read, as CSV next to its page."""
    found = await get_database(session, content.principal, page.id)
    try:
        text, _ = await csvio.rows_csv(session, content.principal, found)
    except ApiError as exc:
        raise ExportTooLarge(
            f"The database {page.title or 'Untitled'} has more than {csvio.EXPORT_LIMIT} rows: "
            "export its rows from the database itself, a view at a time"
        ) from exc
    path = content.paths[page.id].removesuffix(".md") + ".csv"
    archive.text(path, text)
    return path


def _cover_fields(page: Page, exported: dict[uuid.UUID, str]) -> dict[str, Any]:
    """The cover of a page for its front matter: a built-in colour, or the file of its image
    when the export holds it (the requester reads both: covers are served to readers only)."""
    if page.cover_attachment_id is not None and page.cover_attachment_id in exported:
        return {
            "cover": exported[page.cover_attachment_id],
            "cover_offset": page.cover_offset,
        }
    if page.cover_token is not None:
        return {"cover": page.cover_token}
    return {}


async def _write_pages(
    session: AsyncSession,
    content: _Content,
    archive: _Zip,
    progress,
    exported: dict[uuid.UUID, str],
) -> int:
    total = len(content.pages)
    for start in range(0, total, _BATCH):
        batch = content.pages[start : start + _BATCH]
        bodies = await reading.contents(session, [page.id for page in batch])
        html_states = {}
        html_ids = [page.id for page in batch if page.kind is PageKind.HTML]
        if html_ids:
            html_states = dict(
                (
                    await session.execute(
                        visible_pages(content.principal, project_id=content.project_id)
                        .with_only_columns(Page.id, Page.state)
                        .where(
                            Page.id.in_(html_ids),
                            Page.workspace_id == content.workspace.id,
                            Page.kind == PageKind.HTML,
                            Page.trashed_at.is_(None),
                            ~derived.hidden_rules(Page.id).exists(),
                        )
                    )
                ).all()
            )
        inserted = set(
            await session.scalars(
                select(Page.id).where(
                    Page.id.in_([page.id for page in batch]), Page.has_inserted_answer
                )
            )
        )
        # Who wrote it where it was imported from, with no account here.
        named = dict(
            (
                await session.execute(
                    select(Page.id, Page.origin["author"].astext).where(
                        Page.id.in_([page.id for page in batch if page.created_by_id is None]),
                        Page.origin.is_not(None),
                    )
                )
            )
            .tuples()
            .all()
        )
        for page in batch:
            body = bodies[page.id]
            content.source_projects.update(body.project_ids)
            snapshot = _without_generated(body.snapshot)
            items, pages = document.references(snapshot)
            citations = sorted(str(i) for i in items if i in content.items)
            mentions = sorted(
                {
                    str(content.mirrors.get(i, i))
                    for i in items | pages
                    if content.mirrors.get(i, i) in content.paths
                }
            )
            fields: dict[str, Any] = {}
            if page.kind is PageKind.DATABASE:
                rows = await _write_rows(session, content, archive, page)
                fields["rows_file"] = posixpath.basename(rows)
            elif page.id in html_states:
                path = content.paths[page.id].removesuffix(".md") + ".html"
                archive.text(path, html_document.decode(html_states[page.id]))
                fields["html_file"] = posixpath.basename(path)
            header = _front_matter(
                {
                    "id": page.id,
                    "title": page.title,
                    "kind": page.kind,
                    "project": content.projects[page.project_id].name,
                    "project_id": page.project_id,
                    "level": content.levels.get(page.level_rank),
                    "level_rank": page.level_rank,
                    "parent_id": page.parent_id if page.parent_id in content.paths else None,
                    "author": content.people.get(page.created_by_id)
                    if page.created_by_id
                    else named.get(page.id),
                    "created_at": page.created_at.isoformat(),
                    "updated_at": page.updated_at.isoformat(),
                    "citations": citations,
                    "mentions": mentions,
                    **_cover_fields(page, exported),
                    **fields,
                }
            )
            body = page_content_to_markdown(_rewrite(content, page, snapshot) if snapshot else None)
            if page.id in inserted:
                body = mark_inserted_answer(body)
            archive.text(content.paths[page.id], header + body)
        await progress("pages", (start + len(batch)) * 40 // max(total, 1))
    return total


async def _evidence(
    session: AsyncSession, content: _Content, fact_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    evidence: dict[uuid.UUID, list[dict[str, str]]] = {}
    if not fact_ids:
        return evidence
    rows = await session.execute(
        select(FactEvidence.fact_id, FactEvidence.source_id)
        .where(FactEvidence.fact_id.in_(fact_ids))
        .order_by(FactEvidence.created_at, FactEvidence.id)
    )
    for fact_id, source_id in rows:
        if source_id in content.items:
            evidence.setdefault(fact_id, []).append({"item_id": str(source_id)})
        elif content.mirrors.get(source_id) in content.paths:
            evidence.setdefault(fact_id, []).append({"page_id": str(content.mirrors[source_id])})
        elif content.board_mirrors.get(source_id) in content.board_paths:
            board_id = str(content.board_mirrors[source_id])
            evidence.setdefault(fact_id, []).append({"whiteboard_id": board_id})
    return evidence


async def _write_items(
    session: AsyncSession, content: _Content, archive: _Zip, files: dict[uuid.UUID, str], progress
) -> dict[str, int]:
    counts = {"memory_items": 0, "facts": 0}
    ids = sorted(content.items)
    with archive.open("memory/items.jsonl") as out:
        for start in range(0, len(ids), _BATCH):
            dependencies = (
                select(derived.item_inputs.c.project_id)
                .where(derived.item_inputs.c.item_id == MemoryItem.id)
                .distinct()
                .correlate(MemoryItem)
            )
            rows = await session.execute(
                select(MemoryItem, func.array(dependencies.scalar_subquery()))
                .where(
                    MemoryItem.id.in_(ids[start : start + _BATCH]),
                    derived.active_item(MemoryItem.id),
                )
                .order_by(MemoryItem.created_at, MemoryItem.id)
            )
            batch = []
            for item, projects in rows:
                batch.append(item)
                content.source_projects.update(projects)
            evidence = await _evidence(
                session, content, [item.id for item in batch if item.kind is MemoryKind.FACT]
            )
            authors = await people_of.authors(session, content.principal, batch)
            for item, author in zip(batch, authors, strict=True):
                content.item_levels.add(item.level_rank)
                if item.audience_id is not None:
                    content.audience_ids.add(item.audience_id)
                record = {
                    "id": str(item.id),
                    "kind": item.kind,
                    "item_type": item.item_type,
                    "project_id": str(item.project_id),
                    "project": content.projects[item.project_id].name,
                    "level": content.levels.get(item.level_rank),
                    "level_rank": item.level_rank,
                    "restricted_to_audience": item.audience_id is not None,
                    "title": item.title,
                    "body": item.body,
                    "body_format": item.body_format,
                    "summary": item.summary,
                    "labels": item.labels,
                    "provenance": {
                        "source_type": item.source_type,
                        "connection_id": item.connection_id,
                        "external_id": item.external_id,
                        "url": item.url,
                        "author_name": author,
                        "client_name": item.client_name,
                    },
                    "parent_id": str(item.parent_id) if item.parent_id in content.items else None,
                    "occurred_at": item.occurred_at,
                    "created_at": item.created_at,
                    "updated_at": item.updated_at,
                    "attachment": files.get(item.id),
                }
                if item.kind is MemoryKind.FACT:
                    record.update(
                        origin=item.origin,
                        verified=item.verified,
                        evidence=evidence.get(item.id, []),
                    )
                    counts["facts"] += 1
                line = _json_line(record)
                archive.count(len(line))
                out.write(line)
                counts["memory_items"] += 1
            await progress("memory", 40 + (start + len(batch)) * 30 // max(len(ids), 1))
    return counts


async def _attachments(
    session: AsyncSession, content: _Content
) -> list[tuple[Attachment, uuid.UUID | None]]:
    """Readable attachments; the file of a memory item only goes with its item."""
    scope = permissions.access_scope_cte(
        content.principal, workspace_id=content.workspace.id, project_id=content.project_id
    )
    rows = await session.execute(
        select(Attachment, MemoryFile.item_id)
        .select_from(Attachment)
        .join(
            scope,
            permissions.content_visible(
                content.principal,
                scope,
                Attachment.project_id,
                Attachment.level_rank,
                audience_id=Attachment.audience_id,
            ),
        )
        .outerjoin(MemoryFile, MemoryFile.attachment_id == Attachment.id)
        .where(Attachment.trashed_at.is_(None))
        .order_by(Attachment.created_at, Attachment.id)
    )
    return [
        (attachment, item_id)
        for attachment, item_id in rows
        if item_id is None or item_id in content.items
    ]


async def _write_attachments(
    archive: _Zip, attachments: list[tuple[Attachment, uuid.UUID | None]], progress
) -> None:
    storage = get_storage()
    with archive.open("attachments/index.jsonl") as index:
        for attachment, item_id in attachments:
            line = _json_line(
                {
                    "id": str(attachment.id),
                    "path": f"attachments/{attachment.id}/{safe_file_name(attachment.file_name)}",
                    "file_name": attachment.file_name,
                    "content_type": attachment.content_type,
                    "size_bytes": attachment.size_bytes,
                    "sha256": attachment.sha256,
                    "project_id": str(attachment.project_id),
                    "level_rank": attachment.level_rank,
                    "memory_item_id": str(item_id) if item_id else None,
                }
            )
            archive.count(len(line))
            index.write(line)
    for number, (attachment, _) in enumerate(attachments, start=1):
        archive.count(attachment.size_bytes)
        with archive.open(
            f"attachments/{attachment.id}/{safe_file_name(attachment.file_name)}"
        ) as out:
            async for chunk in await storage.open(attachment.storage_key):
                out.write(chunk)
        await progress("attachments", 70 + number * 25 // len(attachments))


def _cards(content: _Content, board: Whiteboard, elements: Any) -> list[dict[str, Any]]:
    """The cards of a whiteboard: each a link to the file of its target, with its title,
    when the export holds the target. Other cards are omitted."""
    here = posixpath.dirname(content.board_paths[board.id])
    pages = {page.id: page.title for page in content.pages}
    boards = {entry.id: entry.title for entry in content.whiteboards}
    cards = []
    for element in elements if isinstance(elements, list) else []:
        card = board_document.card_of(element) if isinstance(element, dict) else None
        if card is None:
            continue
        titles, paths = (
            (boards, content.board_paths) if card.kind == "whiteboard" else (pages, content.paths)
        )
        if card.id not in paths:
            continue
        cards.append(
            {
                "element_id": element.get("id"),
                "kind": card.kind,
                "id": card.id,
                "title": titles[card.id] or "Untitled",
                "path": posixpath.relpath(paths[card.id], here),
            }
        )
    return cards


async def _write_whiteboards(
    session: AsyncSession, content: _Content, archive: _Zip, files: dict[uuid.UUID, str]
) -> int:
    """Each whiteboard as JSON: its Excalidraw elements, and its images as exported files."""
    for start in range(0, len(content.whiteboards), _BATCH):
        batch = content.whiteboards[start : start + _BATCH]
        scenes = dict(
            (
                await session.execute(
                    select(Whiteboard.id, Whiteboard.content_json).where(
                        Whiteboard.id.in_([board.id for board in batch])
                    )
                )
            ).all()
        )
        for board in batch:
            scene = scenes.get(board.id) or {}
            images = {}
            for file_id, reference in (scene.get("files") or {}).items():
                try:
                    attachment_id = uuid.UUID(str(reference.get("attachmentId")))
                except (AttributeError, ValueError):
                    continue
                images[file_id] = {
                    "path": files.get(attachment_id),
                    "mime_type": reference.get("mimeType"),
                }
            record = {
                "id": board.id,
                "title": board.title,
                "project": content.projects[board.project_id].name,
                "project_id": board.project_id,
                "level": content.levels.get(board.level_rank),
                "level_rank": board.level_rank,
                "parent_page_id": board.parent_page_id
                if board.parent_page_id in content.paths
                else None,
                "author": content.people.get(board.created_by_id) if board.created_by_id else None,
                "created_at": board.created_at.isoformat(),
                "updated_at": board.updated_at.isoformat(),
                "elements": [
                    element
                    for element in scene.get("elements") or []
                    if (card := board_document.card_of(element)) is None
                    or card.id
                    in (content.board_paths if card.kind == "whiteboard" else content.paths)
                ],
                "images": images,
                "cards": _cards(content, board, scene.get("elements")),
            }
            archive.text(
                content.board_paths[board.id],
                json.dumps(record, ensure_ascii=False, indent=2, default=str),
            )
    return len(content.whiteboards)


async def _manifest(
    session: AsyncSession, content: _Content, export: Export, counts: dict[str, int]
) -> dict[str, Any]:
    workspace_id, project_id = content.workspace.id, content.project_id
    if project_id is None:
        members = await workspaces.list_members(session, content.principal, workspace_id)
        people = [
            {
                "name": member.name,
                "email": member.email,
                "role": member.role,
                "clearance_rank": member.clearance_rank,
                "status": member.status,
            }
            for member in members
        ]
    else:
        overview = permissions.workspace_access_overview(workspace_id).subquery()
        rows = await session.execute(
            select(User.name, User.email, overview.c.role, overview.c.clearance_rank)
            .join(overview, overview.c.user_id == User.id)
            .where(overview.c.project_id == project_id)
            .order_by(User.name, User.id)
        )
        people = [
            {"name": name, "email": email, "role": role, "clearance_rank": clearance}
            for name, email, role, clearance in rows
        ]
    requester = await session.get_one(User, export.requested_by_id)
    manifest = {
        "format": "syna-export",
        "format_version": FORMAT_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "workspace": {
            "id": str(workspace_id),
            "name": content.workspace.name,
            "kind": content.workspace.kind,
        },
        "project_id": str(project_id) if project_id else None,
        "requested_by": {"id": str(requester.id), "name": requester.name},
        "access_note": ACCESS_NOTE,
        "counts": counts,
        "levels": [{"rank": rank, "name": name} for rank, name in sorted(content.levels.items())],
        "projects": [
            {
                "id": str(project.id),
                "name": project.name,
                "slug": project.slug,
                "visibility": project.visibility,
                "folder": f"pages/{project.slug}",
            }
            for project in content.projects.values()
        ],
        "members": people,
        "layout": {
            "pages": "pages/<project>/<page>.md, children in a folder named after the page; "
            "front matter in YAML (a cover is `cover`: a built-in colour, or the path of its "
            "image in attachments/ with `cover_offset`, 0 top to 100 bottom). A citation links "
            "to memory:<item id>. The rows of a database are its children, and also "
            "<database>.csv next to it (rows_file).",
            "whiteboards": "whiteboards/<project>/<title>.json, or <title>.json in the folder "
            "of the page a whiteboard is kept under (parent_page_id): Excalidraw elements, "
            "and images as paths of attachments/. A whiteboard or a database shown in a page "
            "is a link to its file; so is a card on a whiteboard (cards: title and path only "
            "for what this export holds).",
            "memory": "memory/items.jsonl, one item per line; facts list their evidence.",
            "attachments": "attachments/<id>/<file name>, described in attachments/index.jsonl.",
        },
    }
    return manifest


def _contents(
    content: _Content, attachments: list[tuple[Attachment, uuid.UUID | None]]
) -> dict[str, Any]:
    """What the file holds, for :func:`still_covered`."""
    levels = (
        content.item_levels
        | {page.level_rank for page in content.pages}
        | {board.level_rank for board in content.whiteboards}
        | {attachment.level_rank for attachment, _ in attachments}
    )
    return {
        "level_rank": max(levels, default=None),
        "source_projects_recorded": True,
        "project_ids": sorted(
            str(project_id) for project_id in content.projects.keys() | content.source_projects
        ),
        "page_ids": sorted(str(page.id) for page in content.pages),
        "item_ids": sorted(str(item_id) for item_id in content.items),
        "audience_ids": sorted(str(audience_id) for audience_id in content.audience_ids),
    }


# --- The build --------------------------------------------------------------


async def _set(export_id: uuid.UUID, **values: Any) -> None:
    """Record the state of a build at once, outside the transaction that reads content."""
    async with SessionLocal() as session:
        await session.execute(update(Export).where(Export.id == export_id).values(**values))
        await session.commit()


async def _fail(export_id: uuid.UUID, code: str, message: str) -> None:
    await _set(
        export_id,
        status=ExportStatus.FAILED,
        error_code=code,
        error_message=message,
        finished_at=func.now(),
    )


async def build(session: AsyncSession, export_id: uuid.UUID) -> ExportStatus | None:
    """Build the zip of an export as its requester may read the workspace today."""
    lock = func.pg_try_advisory_xact_lock(func.hashtextextended(f"exports.build:{export_id}", 0))
    if not await session.scalar(select(lock)):
        return None
    export = await session.get(Export, export_id)
    if export is None or export.status not in (ExportStatus.QUEUED, ExportStatus.RUNNING):
        return None
    if not await permissions.lock_active_tenancy(session, export.workspace_id, export.project_id):
        return None
    principal = await principal_of_user(session, export.requested_by_id)
    if export.two_step_verified and not principal.two_step_verified:
        # The request satisfied the two-step requirement of this workspace (a session
        # opened through single sign-on, for one): only that is taken from it, and only
        # for this workspace. Role, clearance, projects and audiences are read now.
        principal = dataclasses.replace(
            principal, two_step_verified=True, workspace_id=export.workspace_id
        )
    try:
        await ensure_can_export(session, principal, export.workspace_id, export.project_id)
    except ApiError:
        await _fail(
            export_id,
            "no_access",
            "You no longer manage this workspace or project, so the export was stopped",
        )
        return ExportStatus.FAILED
    await _set(
        export_id,
        status=ExportStatus.RUNNING,
        stage="pages",
        progress=0,
        started_at=func.now(),
        error_code=None,
        error_message=None,
    )

    async def progress(stage: str, percent: int) -> None:
        await _set(export_id, stage=stage, progress=min(percent, 99))

    with tempfile.TemporaryFile() as handle:
        archive = _Zip(handle, limit_bytes())
        try:
            content = await _gather(session, principal, export)
            attachments = await _attachments(session, content)
            files = {
                item_id: f"attachments/{attachment.id}/{safe_file_name(attachment.file_name)}"
                for attachment, item_id in attachments
                if item_id is not None
            }
            exported = {
                attachment.id: f"attachments/{attachment.id}/{safe_file_name(attachment.file_name)}"
                for attachment, _ in attachments
            }
            counts = {"pages": await _write_pages(session, content, archive, progress, exported)}
            counts["databases"] = sum(page.kind is PageKind.DATABASE for page in content.pages)
            counts.update(await _write_items(session, content, archive, files, progress))
            counts["whiteboards"] = await _write_whiteboards(session, content, archive, exported)
            await _write_attachments(archive, attachments, progress)
            counts["attachments"] = len(attachments)
            manifest = await _manifest(session, content, export, counts)
            archive.text("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            await progress("packing", 99)
            contents = _contents(content, attachments)
            inputs = await session.scalars(
                select(func.unnest(ContentDependency.source_ids))
                .where(
                    ContentDependency.target_id.in_(
                        [*content.items, *content.paths, *content.board_paths]
                    )
                )
                .distinct()
            )
            contents["source_ids"] = sorted(map(str, inputs))
            size = archive.finish()
            key = storage_key(export_id)
            await get_storage().write(key, archive.chunks())
        except ExportTooLarge as exc:
            limit = get_settings().export_max_mb
            await _fail(
                export_id,
                "too_large",
                exc.message
                or f"The export would be larger than {limit} MB: export one project at a time, "
                "or ask the operator to raise SYNA_EXPORT_MAX_MB",
            )
            return ExportStatus.FAILED
        except Exception:
            await _fail(
                export_id,
                "failed",
                "Something went wrong while preparing the export. Try again; if it fails again, "
                "the operator can find the error on the status page",
            )
            raise
        finally:
            archive.discard()
    await _set(
        export_id,
        status=ExportStatus.READY,
        stage=None,
        progress=100,
        counts=counts,
        contents=contents,
        size_bytes=size,
        storage_key=key,
        finished_at=func.now(),
        expires_at=datetime.now(UTC) + lifetime(),
    )
    return ExportStatus.READY
