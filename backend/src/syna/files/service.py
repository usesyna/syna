"""Uploading files into memory, their extraction state, and the attachment following its item.

Functions add and flush; the caller commits.
"""

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, limits, permissions
from syna.automations.gradual import Import, importing, was_read
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.files import scan
from syna.files.extract import (
    NO_TEXT_SCAN,
    Extraction,
    ExtractionState,
    FileType,
    detect,
    join_pages,
)
from syna.files.isolation import extract_isolated
from syna.files.models import MemoryFile
from syna.memory import service as memory
from syna.memory.access import get_manageable, get_readable
from syna.memory.errors import Conflict, ItemNotFound
from syna.memory.models import MemoryItem
from syna.permissions import Principal, Role
from syna.ratelimit import RateLimiter
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.download import INLINE_TYPES
from syna.storage.models import Attachment, AttachmentPurpose

MAX_FILES_PER_UPLOAD = 20
# A queued extraction that has not finished after this long is queued again.
STALE_EXTRACTION = timedelta(minutes=15)
logger = logging.getLogger(__name__)

_HEAD_SIZE = 8192
SCAN_TASK = "files.read_scan"
# Files stored before scans were read, looked at in one night.
REREAD_PER_NIGHT = 500
# The nights a file that cannot be looked at is tried.
REREAD_ATTEMPTS = 3
_MISSING = "The stored file is missing"

person_retries = RateLimiter(limits.FILE_RETRIES_PER_HOUR_PER_PERSON, 3600.0)
file_retries = RateLimiter(limits.FILE_RETRIES_PER_HOUR_PER_FILE, 3600.0)


@dataclass(frozen=True, slots=True)
class StoredFile:
    item: MemoryItem
    file: MemoryFile
    attachment: Attachment | None


async def _queue_extraction(session: AsyncSession, file: MemoryFile) -> None:
    await jobs.enqueue(
        session,
        "files.extract_text",
        file_id=file.id,
        idempotency_key=f"files.extract_text:{file.id}",
    )


async def _queue_scan(session: AsyncSession, file_id: uuid.UUID, **reread: str) -> None:
    await jobs.enqueue(
        session,
        SCAN_TASK,
        file_id=file_id,
        idempotency_key=f"{SCAN_TASK}:{file_id}",
        # One file at a time on the whole server (:func:`next_scan` says which); new files go
        # before old ones.
        lock=SCAN_TASK,
        priority=-10 if reread else 0,
        **reread,
    )


async def upload_files(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    uploads: Sequence[UploadFile],
    *,
    level_rank: int | None = None,
    audience_id: uuid.UUID | None = None,
    client_name: str | None = None,
    use_mime_hint: bool = False,
    upload_batch_id: uuid.UUID | None = None,
) -> list[StoredFile]:
    """Store each upload as a memory item with its attachment and queue its extraction.

    Editor role on the project; the level defaults to the project's and is never
    above the caller's clearance. Any file over the upload limit refuses the
    whole request before anything is stored. The files join ``upload_batch_id`` when
    the client chose one (a client uploading one file per request sends the same id
    with each), otherwise the uploader's batch of the last 90 seconds or a new one.
    """
    if not uploads:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose at least one file")
    if len(uploads) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Upload at most {MAX_FILES_PER_UPLOAD} files at a time",
        )
    limit = storage.upload_limit_bytes()
    for upload in uploads:
        if upload.size is not None and upload.size > limit:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"{storage.safe_file_name(upload.filename)} is larger than the limit of "
                f"{get_settings().upload_max_mb} MB",
            )
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    stored = []
    for upload in uploads:
        name = storage.safe_file_name(upload.filename)
        head = await upload.read(_HEAD_SIZE)
        await upload.seek(0)
        file_type, content_type = detect(head, name)
        if use_mime_hint and content_type == storage.DEFAULT_CONTENT_TYPE:
            hint = storage.safe_content_type(upload.content_type)
            if hint not in INLINE_TYPES:
                content_type = hint
        item = await memory.create_file_item(
            session,
            principal,
            project_id=project_id,
            title=name,
            level_rank=level_rank,
            metadata={"file_name": name},
            client_name=client_name,
        )
        # Uploaded to a restricted database row: only who reads the row reads the file.
        item.audience_id = audience_id
        attachment = await storage.create_attachment(
            session,
            access,
            upload,
            file_name=name,
            content_type=content_type,
            level_rank=item.level_rank,
            purpose=AttachmentPurpose.MEMORY_FILE,
            audience_id=audience_id,
            token_id=principal.token_id,
            client_name=client_name,
            upload_batch_id=upload_batch_id,
        )
        file = MemoryFile(
            item_id=item.id,
            attachment_id=attachment.id,
            file_type=file_type,
            extraction_state=ExtractionState.QUEUED,
        )
        session.add(file)
        await session.flush()
        await _queue_extraction(session, file)
        stored.append(StoredFile(item, file, attachment))
    return stored


async def _with_file(session: AsyncSession, item: MemoryItem) -> StoredFile:
    file = await session.scalar(select(MemoryFile).where(MemoryFile.item_id == item.id))
    if file is None:
        raise ItemNotFound("This memory item has no file")
    attachment = await session.get(Attachment, file.attachment_id) if file.attachment_id else None
    return StoredFile(item, file, attachment)


async def get_file(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> StoredFile:
    """The file of an item the caller can read."""
    return await _with_file(session, await get_readable(session, principal, item_id))


def _count_retry(principal: Principal, file: MemoryFile) -> None:
    for limiter, key in (
        (file_retries, file.id),
        (person_retries, principal.user_id),
    ):
        if (wait := limiter.hit(str(key))) is not None:
            raise ApiError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "memory_file.retry_limited",
                "This text was read again many times in the last hour: try again later",
                params={"retry_after": wait, "limit": limiter.limit},
                headers={"Retry-After": str(wait)},
            )


async def retry_extraction(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID
) -> StoredFile:
    """Extract the text of a file again (editor role), for example after a failure."""
    item, _ = await get_manageable(session, principal, item_id)
    stored = await _with_file(session, item)
    file = stored.file
    if file.extraction_state in (ExtractionState.QUEUED, ExtractionState.SCANNING):
        raise Conflict("The text of this file is already being extracted")
    _count_retry(principal, file)
    file.extraction_state = ExtractionState.QUEUED
    file.extraction_detail = None
    file.extraction_requested_at = datetime.now(UTC)
    await session.flush()
    await _queue_extraction(session, file)
    await events.emit(
        session,
        "memory_file.retry_extraction",
        workspace_id=item.workspace_id,
        target_type="memory_item",
        target_id=item.id,
        metadata={"project_id": item.project_id},
    )
    return stored


# --- Extraction -------------------------------------------------------------


async def _read(attachment: Attachment) -> bytes:
    chunks = await get_storage().open(attachment.storage_key)
    return b"".join([chunk async for chunk in chunks])


async def _active(session: AsyncSession, file_id: uuid.UUID) -> bool:
    tenancy = (
        await session.execute(
            select(MemoryItem.workspace_id, MemoryItem.project_id)
            .join(MemoryFile, MemoryFile.item_id == MemoryItem.id)
            .where(MemoryFile.id == file_id)
        )
    ).one_or_none()
    return tenancy is not None and await permissions.lock_active_tenancy(session, *tenancy)


async def _extract(session: AsyncSession, file: MemoryFile) -> tuple[Extraction, bytes]:
    """What a stored file says, and its bytes (empty when they were not read)."""
    settings = get_settings()
    attachment = await session.get(Attachment, file.attachment_id) if file.attachment_id else None
    if attachment is None:
        return Extraction(ExtractionState.FAILED, file.file_type, detail=_MISSING), b""
    if attachment.size_bytes > settings.extract_max_mb * 2**20:
        # Not read: the size alone decides, whatever the type.
        detail = f"Text is extracted from files up to {settings.extract_max_mb} MB"
        return Extraction(ExtractionState.TOO_LARGE, file.file_type, detail=detail), b""
    try:
        data = await _read(attachment)
    except BlobNotFound:
        return Extraction(ExtractionState.FAILED, file.file_type, detail=_MISSING), b""
    result = await extract_isolated(
        data,
        file_name=attachment.file_name,
        file_type=file.file_type,
        max_bytes=settings.extract_max_mb * 2**20,
        max_pages=settings.extract_max_pages,
        max_chars=settings.extract_max_chars,
        timeout_seconds=settings.extract_timeout_seconds,
        memory_bytes=settings.extract_memory_mb * 2**20,
    )
    return result, data


async def _store(
    session: AsyncSession,
    file: MemoryFile,
    result: Extraction,
    *,
    scanned_pages: int | None = None,
    scan_texts: dict[str, str] | None = None,
    complete: bool = True,
    poorer: bool = False,
) -> ExtractionState:
    """``poorer``: pages read before were not read this time. The text there is stays then,
    as when the file could not be read at all."""
    before = file.extraction_state
    item = await session.get(MemoryItem, file.item_id)
    if (poorer or result.state not in (ExtractionState.DONE, ExtractionState.NO_TEXT)) and (
        complete and item is not None and item.body
    ):
        result = replace(
            result,
            state=ExtractionState.DONE if result.state is ExtractionState.NO_TEXT else result.state,
            detail=f"{result.detail}. {_KEPT}" if result.detail else None,
            text=item.body,
            body_format=item.body_format,
            page_count=result.page_count or file.page_count,
            truncated=file.truncated,
        )
        scanned_pages, scan_texts = file.scanned_pages, file.scan_texts
    file.file_type = result.file_type
    file.extraction_state = result.state
    file.extraction_detail = result.detail
    file.page_count = result.page_count
    file.truncated = result.truncated
    file.scanned_pages = scanned_pages
    if complete:
        file.scan_texts = scan_texts
    file.extracted_at = datetime.now(UTC) if complete else None
    await session.flush()
    await memory.set_extracted_text(
        session,
        file.item_id,
        result.text,
        body_format=result.body_format,
        complete=complete,
        waited=before in (ExtractionState.QUEUED, ExtractionState.SCANNING),
        announce=before is ExtractionState.SCANNING,
    )
    if complete:
        await was_read(session, file.item_id)
    return result.state


_KEPT = "The text read before was kept"


def _scans_enabled() -> bool:
    return get_settings().scan_max_pages > 0


async def run_extraction(session: AsyncSession, file_id: uuid.UUID) -> ExtractionState | None:
    """Extract the text of a queued file and store the outcome; the caller commits.

    Does nothing (returns None) when the file is gone or no longer queued, so a
    job that runs twice is harmless. A file with scanned pages keeps its written text and
    waits for :func:`run_scan`.
    """
    if not await _active(session, file_id):
        return None
    file = await session.get(MemoryFile, file_id, with_for_update=True, populate_existing=True)
    if file is None or file.extraction_state is not ExtractionState.QUEUED:
        return None
    result, _ = await _extract(session, file)
    if not result.scans:
        looked = result.state in (ExtractionState.DONE, ExtractionState.NO_TEXT)
        return await _store(session, file, result, scanned_pages=0 if looked else None)
    if not _scans_enabled() or not await scan.languages():
        missing = replace(result, detail=_not_read(result))
        return await _store(session, file, missing, poorer=bool(file.scanned_pages))
    if file.scanned_pages:
        # Asked again: the text read before stays until there is a new one.
        file.extraction_state = ExtractionState.SCANNING
    else:
        waiting = replace(result, state=ExtractionState.SCANNING, detail=None)
        await _store(session, file, waiting, complete=False)
    await _queue_scan(session, file.id)
    return ExtractionState.SCANNING


def _not_read(result: Extraction) -> str:
    """Why the scanned pages of a file are missing from its text."""
    why = "Tesseract is not installed on this server" if _scans_enabled() else "it is turned off"
    if result.file_type is FileType.IMAGE or not result.text:
        return f"Scans and photos are not read here: {why}"
    return f"{len(result.scans)} scanned pages were not read: {why}"


async def next_scan(session: AsyncSession) -> uuid.UUID | None:
    """The file whose scans are read now: workspaces take turns, then the people of one, then
    the files of one person in their order. Each job reads one, whichever it was queued for."""
    recent = MemoryFile.scan_started_at > datetime.now(UTC) - timedelta(days=1)
    whose = MemoryItem.created_by_user_id
    served = (
        select(
            MemoryItem.workspace_id,
            whose.label("person"),
            func.max(MemoryFile.scan_started_at).label("last"),
        )
        .join(MemoryFile, MemoryFile.item_id == MemoryItem.id)
        .where(recent)
        .group_by(MemoryItem.workspace_id, whose)
        .cte("served")
    )
    workspace = (
        select(func.max(served.c.last))
        .where(served.c.workspace_id == MemoryItem.workspace_id)
        .correlate(MemoryItem)
        .scalar_subquery()
    )
    person = (
        select(served.c.last)
        .where(
            served.c.workspace_id == MemoryItem.workspace_id,
            served.c.person.is_not_distinct_from(whose),
        )
        .correlate(MemoryItem)
        .scalar_subquery()
    )
    file_id = await session.scalar(
        select(MemoryFile.id)
        .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
        .where(
            MemoryFile.extraction_state == ExtractionState.SCANNING,
            permissions.active_project(MemoryItem.project_id),
        )
        .order_by(
            workspace.asc().nulls_first(),
            person.asc().nulls_first(),
            MemoryFile.extraction_requested_at,
            MemoryFile.id,
        )
        .limit(1)
    )
    if file_id is not None:
        await session.execute(
            update(MemoryFile)
            .where(MemoryFile.id == file_id)
            .values(scan_started_at=datetime.now(UTC))
        )
    return file_id


async def run_scan(file_id: uuid.UUID, *, until: datetime | None = None) -> ExtractionState | None:
    """Read the scanned pages of a file and store its whole text, pages in their order.

    It can take minutes: nothing is locked and no connection is held meanwhile, and the
    outcome is dropped if the file was asked for again or is gone. In a trashed project the
    file waits for the restore.

    With ``until``, the file was stored before scans were read: it is looked at only before
    that time, and its new text starts no wave of rules (``automations.gradual``).
    """
    if until is not None and datetime.now(UTC) >= until:
        return None  # The night is over: the next one takes it.

    def wanted(file: MemoryFile | None) -> bool:
        if file is None:
            return False
        if until is not None:
            return file.scanned_pages is None and file.extraction_state in _REREAD_STATES
        return file.extraction_state is ExtractionState.SCANNING

    async with SessionLocal() as session:
        file = await session.get(MemoryFile, file_id)
        if not wanted(file):
            return None
        asked = file.extraction_requested_at
        known = {int(page): text for page, text in (file.scan_texts or {}).items()}
        result, data = await _extract(session, file)
    failed = result.state in (ExtractionState.FAILED, ExtractionState.TOO_LARGE)
    try:
        read, scanned, texts = await _with_scans(result, data, known)
    except Exception:
        # Said on the file, which can be retried: the sweeper would try it forever.
        logger.exception("The scans of file %s could not be read", file_id)
        broken = "The file could not be read: it may be damaged"
        failed, scanned, texts = True, None, None
        read = replace(result, state=ExtractionState.FAILED, detail=broken)
    async with SessionLocal() as session:
        if not await _active(session, file_id):
            return None
        file = await session.get(MemoryFile, file_id, with_for_update=True)
        if not wanted(file) or file.extraction_requested_at != asked:
            return None
        if until is not None and failed:
            # The error may pass: tried again the next nights, but not forever.
            file.scan_attempts += 1
            if file.scan_attempts >= REREAD_ATTEMPTS:
                file.scanned_pages = 0
            state = file.extraction_state
        elif until is not None and not result.scans:
            # Nothing new: a text read before is not touched.
            file.scanned_pages = 0
            state = file.extraction_state
        else:
            with importing(Import() if until is not None else None):
                state = await _store(session, file, read, scanned_pages=scanned, scan_texts=texts)
        await session.commit()
        return state


async def _with_scans(
    result: Extraction, data: bytes, known: Mapping[int, str]
) -> tuple[Extraction, int | None, dict[str, str] | None]:
    """The outcome with the text of its scanned pages, how many gave some and what each says.
    Only the pages missing from those ``known`` from before are read or, when none is, all of
    them again: one that gives nothing this time keeps its text."""
    if not result.scans:
        looked = result.state in (ExtractionState.DONE, ExtractionState.NO_TEXT)
        return result, 0 if looked else None, None
    settings = get_settings()
    wanted = result.scans[: settings.scan_max_pages]
    missing = [page for page in wanted if page not in known] or wanted
    found = await scan.read_scan(
        data,
        missing,
        file_type=result.file_type,
        page_seconds=settings.scan_page_seconds,
        total_seconds=settings.scan_max_minutes * 60,
        memory_bytes=settings.extract_memory_mb * 2**20,
    )
    pages = list(result.pages)
    texts = known | {page: text or known.get(page, "") for page, text in found.texts.items()}
    for number, text in texts.items():
        # A page with a stamp or a number keeps it when the scan gave less.
        pages[number] = max(text, pages[number], key=len)
    text = join_pages(pages).replace("\x00", "")
    scanned = sum(1 for text in texts.values() if text)
    total, detail = len(result.scans), None
    if total > len(wanted):
        detail = f"The file has {total} scanned pages: only the first {len(wanted)} were read"
    elif found.unread:
        detail = f"{len(found.unread)} of {total} scanned pages could not be read"
        if not known.keys().isdisjoint(found.unread):
            detail = f"{detail}. {_KEPT}"
    state = ExtractionState.DONE
    if not text:
        state = ExtractionState.FAILED if detail else ExtractionState.NO_TEXT
        detail = detail or NO_TEXT_SCAN
    cut = len(text) > settings.extract_max_chars
    return (
        replace(
            result,
            state=state,
            text=text[: settings.extract_max_chars],
            detail=detail,
            truncated=result.truncated or cut,
        ),
        scanned,
        {str(page): said.replace("\x00", "") for page, said in texts.items()},
    )


_REREAD_STATES = (ExtractionState.DONE, ExtractionState.NO_TEXT, ExtractionState.UNSUPPORTED)


async def queue_rereads(session: AsyncSession, *, until: datetime) -> int:
    """Have the PDF files and images stored before scans were read looked at, one at a time
    until ``until``; the rest waits for the next night. Nothing when scans cannot be read."""
    if not _scans_enabled() or not await scan.languages():
        return 0
    # The most recent of each workspace first, then the second of each, and so on.
    turn = func.row_number().over(
        partition_by=MemoryItem.workspace_id,
        order_by=(MemoryFile.scan_attempts, MemoryFile.extraction_requested_at.desc()),
    )
    waiting = await session.scalars(
        select(MemoryFile.id)
        .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
        .join(Attachment, Attachment.id == MemoryFile.attachment_id)
        .where(
            MemoryFile.scanned_pages.is_(None),
            # One over the limit waits for a higher one, without a try of its own.
            Attachment.size_bytes <= get_settings().extract_max_mb * 2**20,
            MemoryFile.extraction_state.in_(_REREAD_STATES),
            MemoryFile.file_type.in_((FileType.PDF, FileType.IMAGE)),
            MemoryItem.trashed_at.is_(None),
            permissions.active_project(MemoryItem.project_id),
        )
        .order_by(MemoryFile.scan_attempts, turn, MemoryFile.extraction_requested_at.desc())
        .limit(REREAD_PER_NIGHT)
    )
    ids = list(waiting)
    for file_id in ids:
        await _queue_scan(session, file_id, until=until.isoformat())
    return len(ids)


def _pending_extractions():
    return (
        select(MemoryFile.id)
        .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
        .where(
            MemoryFile.extraction_state.in_((ExtractionState.QUEUED, ExtractionState.SCANNING)),
            permissions.active_project(MemoryItem.project_id),
        )
    )


async def _resume_extractions(session: AsyncSession, event: events.Event) -> None:
    pending = _pending_extractions().where(MemoryItem.workspace_id == event.workspace_id)
    if event.action == "project.restore":
        pending = pending.where(MemoryItem.project_id == event.target_id)
    await requeue(session, list(await session.scalars(pending)))


events.subscribe(_resume_extractions, actions=("workspace.restore", "project.restore"))


async def stale_extractions(session: AsyncSession, *, limit: int = 500) -> list[uuid.UUID]:
    """Files queued for longer than an extraction should take."""
    rows = await session.scalars(
        _pending_extractions()
        .where(
            MemoryFile.extraction_requested_at < datetime.now(UTC) - STALE_EXTRACTION,
        )
        .limit(limit)
    )
    return list(rows)


async def requeue(session: AsyncSession, file_ids: Sequence[uuid.UUID]) -> None:
    files = await session.scalars(select(MemoryFile).where(MemoryFile.id.in_(file_ids)))
    for file in files:
        if file.extraction_state is ExtractionState.SCANNING:
            await _queue_scan(session, file.id)
        else:
            await _queue_extraction(session, file)


# --- The attachment follows its item ----------------------------------------


async def _follow_item(session: AsyncSession, event: events.Event) -> None:
    """Keep the attachment of a file item at the item's level, trash state and existence."""
    if event.target_type != "memory_item" or event.target_id is None:
        return
    row = (
        await session.execute(
            select(MemoryFile.attachment_id, MemoryItem.level_rank, MemoryItem.trashed_at)
            .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
            .where(MemoryFile.item_id == uuid.UUID(event.target_id))
        )
    ).one_or_none()
    if row is None or row.attachment_id is None:
        return
    if event.action == "memory_item.purge":
        await storage.purge_attachments(session, [row.attachment_id])
        return
    attachment = await session.get(Attachment, row.attachment_id, with_for_update=True)
    if attachment is None:
        return
    attachment.level_rank = row.level_rank
    attachment.trashed_at = row.trashed_at
    await session.flush()


events.subscribe(
    _follow_item,
    actions=(
        "memory_item.trash",
        "memory_item.restore",
        "memory_item.purge",
        "memory_item.raise_level",
        "memory_item.lower_level",
    ),
)
