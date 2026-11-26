"""Uploading files into memory, their extraction state, and the attachment following its item.

Functions add and flush; the caller commits.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions
from syna.config import get_settings
from syna.files.extract import Extraction, ExtractionState, detect
from syna.files.isolation import extract_isolated
from syna.files.models import MemoryFile
from syna.memory import service as memory
from syna.memory.access import get_manageable, get_readable, readable
from syna.memory.errors import Conflict, ItemNotFound
from syna.memory.models import MemoryItem
from syna.permissions import Principal, Role
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.download import INLINE_TYPES
from syna.storage.models import Attachment, AttachmentPurpose

MAX_FILES_PER_UPLOAD = 20
# A queued extraction that has not finished after this long is queued again.
STALE_EXTRACTION = timedelta(minutes=15)
_HEAD_SIZE = 8192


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


async def upload_files(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    uploads: Sequence[UploadFile],
    *,
    level_rank: int | None = None,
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
        attachment = await storage.create_attachment(
            session,
            access,
            upload,
            file_name=name,
            content_type=content_type,
            level_rank=item.level_rank,
            purpose=AttachmentPurpose.MEMORY_FILE,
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


async def list_files(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID, *, limit: int = 100
) -> list[StoredFile]:
    """Files of a project the caller can read, newest first."""
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    rows = await session.execute(
        select(MemoryItem, MemoryFile, Attachment)
        .join_from(MemoryItem, scope, readable(principal, scope))
        .join_from(MemoryItem, MemoryFile, MemoryFile.item_id == MemoryItem.id)
        .outerjoin_from(MemoryFile, Attachment, Attachment.id == MemoryFile.attachment_id)
        .order_by(MemoryItem.created_at.desc(), MemoryItem.id)
        .limit(limit)
    )
    return [StoredFile(*row) for row in rows]


async def retry_extraction(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID
) -> StoredFile:
    """Extract the text of a file again (editor role), for example after a failure."""
    item, _ = await get_manageable(session, principal, item_id)
    stored = await _with_file(session, item)
    file = stored.file
    if file.extraction_state is ExtractionState.QUEUED:
        raise Conflict("The text of this file is already being extracted")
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


async def run_extraction(session: AsyncSession, file_id: uuid.UUID) -> ExtractionState | None:
    """Extract the text of a queued file and store the outcome; the caller commits.

    Does nothing (returns None) when the file is gone or no longer queued, so a
    job that runs twice is harmless.
    """
    tenancy = (
        await session.execute(
            select(MemoryItem.workspace_id, MemoryItem.project_id)
            .join(MemoryFile, MemoryFile.item_id == MemoryItem.id)
            .where(MemoryFile.id == file_id)
        )
    ).one_or_none()
    if tenancy is None or not await permissions.lock_active_tenancy(session, *tenancy):
        return None
    file = await session.get(MemoryFile, file_id, with_for_update=True, populate_existing=True)
    if file is None or file.extraction_state is not ExtractionState.QUEUED:
        return None
    settings = get_settings()
    attachment = await session.get(Attachment, file.attachment_id) if file.attachment_id else None
    result: Extraction
    if attachment is None:
        result = Extraction(
            ExtractionState.FAILED, file.file_type, detail="The stored file is missing"
        )
    elif attachment.size_bytes > settings.extract_max_mb * 2**20:
        # Not read: the size alone decides, whatever the type.
        result = Extraction(
            ExtractionState.TOO_LARGE,
            file.file_type,
            detail=f"Text is extracted from files up to {settings.extract_max_mb} MB",
        )
    else:
        try:
            data = await _read(attachment)
        except BlobNotFound:
            result = Extraction(
                ExtractionState.FAILED, file.file_type, detail="The stored file is missing"
            )
        else:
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
    file.file_type = result.file_type
    file.extraction_state = result.state
    file.extraction_detail = result.detail
    file.page_count = result.page_count
    file.truncated = result.truncated
    file.extracted_at = datetime.now(UTC)
    await session.flush()
    await memory.set_extracted_text(
        session, file.item_id, result.text, body_format=result.body_format
    )
    return result.state


def _pending_extractions():
    return (
        select(MemoryFile.id)
        .join(MemoryItem, MemoryItem.id == MemoryFile.item_id)
        .where(
            MemoryFile.extraction_state == ExtractionState.QUEUED,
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
    for file_id in file_ids:
        await jobs.enqueue(
            session,
            "files.extract_text",
            file_id=file_id,
            idempotency_key=f"files.extract_text:{file_id}",
        )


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
