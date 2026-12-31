"""Attachments: upload, lookup through the access scope, trash, purge and usage."""

import hashlib
import logging
import re
import unicodedata
import uuid
from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import takewhile
from typing import Protocol

from fastapi import status
from pydantic import BaseModel
from sqlalchemy import and_, delete, event, func, or_, select, tuple_, update
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.util.concurrency import await_only

from syna import events, jobs, permissions
from syna.config import get_settings
from syna.db import _COMMIT_SENT
from syna.errors import ApiError
from syna.pages.models import Page
from syna.permissions import Principal, ProjectAccess, Role
from syna.storage.backend import CHUNK_SIZE, get_storage
from syna.storage.models import (
    LISTED_PURPOSES,
    Attachment,
    AttachmentPurpose,
)
from syna.workspaces import hold
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, Workspace, WorkspaceKind

logger = logging.getLogger(__name__)

TRASH_RETENTION = timedelta(days=get_settings().trash_retention_days)
# A file uploaded within this time of the uploader's previous one joins its batch.
BATCH_WINDOW = timedelta(seconds=90)
# Names the batches clients choose, per project and uploader.
_BATCH_KEYS = uuid.UUID("5d6f1f4e-8a43-4b8e-9c2e-1f0a7b3c6d21")
DEFAULT_CONTENT_TYPE = "application/octet-stream"

_CONTENT_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*")
_UNSAFE_NAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
# Those no name has a use for, and those that turn the letters around them: "fdp.exe" would be
# shown as "exe.pdf".
_UNSHOWN_NAME_CHARS = re.compile("[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")


class Readable(Protocol):
    async def read(self, size: int = -1) -> bytes: ...


class WorkspaceStorageUsage(BaseModel):
    workspace_id: uuid.UUID
    name: str
    # A personal workspace is named after the person: the kind tells it from a company one.
    kind: WorkspaceKind
    attachments: int
    bytes: int
    trashed_bytes: int


class StorageUsage(BaseModel):
    attachments: int
    bytes: int
    trashed_bytes: int
    workspaces: list[WorkspaceStorageUsage]
    disk_total_bytes: int | None
    disk_free_bytes: int | None


def upload_limit_bytes() -> int:
    return get_settings().upload_max_mb * 1024 * 1024


def safe_file_name(name: str | None) -> str:
    """A display name without directories, control or reserved characters."""
    return _named(name, _UNSAFE_NAME_CHARS)


def shown_file_name(name: str | None) -> str:
    """The name a file had somewhere else, for people to read: with the characters some disks
    refuse. :func:`safe_file_name` where it becomes the path of a file."""
    return _named(name, _UNSHOWN_NAME_CHARS)


def _named(name: str | None, unwanted: re.Pattern[str]) -> str:
    name = unicodedata.normalize("NFC", name or "")
    name = re.split(r"[/\\]", name)[-1]
    name = unwanted.sub("_", name).strip(" .")
    if len(name) > 255:
        stem, dot, extension = name.rpartition(".")
        if dot and 0 < len(extension) <= 16:
            name = f"{stem[: 254 - len(extension)]}.{extension}"
        else:
            name = name[:255]
    return name or "file"


def safe_content_type(value: str | None) -> str:
    value = (value or "").split(";")[0].strip().lower()
    return value if len(value) <= 127 and _CONTENT_TYPE.fullmatch(value) else DEFAULT_CONTENT_TYPE


def too_large_error(limit_bytes: int | None = None) -> ApiError:
    limit = get_settings().upload_max_mb if limit_bytes is None else limit_bytes // 2**20
    return ApiError(
        status.HTTP_413_CONTENT_TOO_LARGE,
        "attachment.too_large",
        f"The file is larger than the limit of {limit} MB",
        params={"limit_mb": limit},
    )


_PENDING_BLOBS = "syna_pending_blobs"
_CONNECTIONS = "syna_blob_connections"


def _note_connection(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    session.info[_CONNECTIONS].add(connection)


def _keep_committed_blobs(session: Session) -> None:
    transaction = session.get_nested_transaction() or session.get_transaction()
    pending = session.info[_PENDING_BLOBS]
    keys = pending.pop(transaction, [])
    if transaction is not None and transaction.nested and keys:
        # A released savepoint still depends on its parent's commit.
        pending.setdefault(transaction.parent, []).extend(keys)


def _discard_uncommitted_blobs(session: Session, transaction: SessionTransaction) -> None:
    keys = session.info[_PENDING_BLOBS].pop(transaction, [])
    connections = session.info[_CONNECTIONS] if transaction.parent is None else []
    if connections:
        session.info[_CONNECTIONS] = set()
    if any(connection in _COMMIT_SENT for connection in connections):
        # COMMIT may still be running or may have succeeded with its acknowledgement
        # lost: an unreferenced blob is harmless, a missing one is not.
        return
    for key in keys:
        # Each blob on its own, and never in place of the error that ended the transaction.
        try:
            await_only(get_storage().delete(key))
        except Exception:
            logger.exception("Removing an uncommitted blob failed")


def _track_blob(session: AsyncSession, key: str, connection: Connection) -> None:
    """Remove a new blob if its attachment transaction rolls back or closes."""
    sync = session.sync_session
    if _PENDING_BLOBS not in sync.info:
        sync.info[_PENDING_BLOBS] = {}
        sync.info[_CONNECTIONS] = set()
        event.listen(sync, "after_begin", _note_connection)
        # Mark the bytes committed before any post-commit notification can fail.
        event.listen(sync, "after_commit", _keep_committed_blobs, insert=True)
        event.listen(sync, "after_transaction_end", _discard_uncommitted_blobs)
    sync.info[_CONNECTIONS].add(connection)
    transaction = sync.get_nested_transaction() or sync.get_transaction()
    sync.info[_PENDING_BLOBS].setdefault(transaction, []).append(key)


async def write_blob(session: AsyncSession, key: str, data: bytes) -> None:
    """Store a blob that a row of another domain will name, in the session's transaction:
    it is removed again if the transaction rolls back or closes without a commit."""

    async def chunks() -> AsyncIterator[bytes]:
        for start in range(0, len(data), CHUNK_SIZE):
            yield data[start : start + CHUNK_SIZE]

    connection = await session.connection()
    await get_storage().write(key, chunks())
    _track_blob(session, key, connection.sync_connection)


async def write_upload(session: AsyncSession, key: str, upload: Readable) -> int:
    """As :func:`write_blob`, from an upload as it is read: its size, within the limit."""
    limit = upload_limit_bytes()
    size = 0

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal size
        while chunk := await upload.read(CHUNK_SIZE):
            size += len(chunk)
            if size > limit:
                raise too_large_error(limit)
            yield chunk

    connection = await session.connection()
    await get_storage().write(key, chunks())
    _track_blob(session, key, connection.sync_connection)
    return size


async def _store(
    session: AsyncSession,
    upload: Readable,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None,
    level_rank: int | None,
    file_name: str | None,
    content_type: str | None,
    purpose: AttachmentPurpose,
    audience_id: uuid.UUID | None = None,
    token_id: uuid.UUID | None = None,
    client_name: str | None = None,
    upload_batch_id: uuid.UUID | None = None,
    upload_batch_chosen: bool = False,
    limit_bytes: int | None = None,
) -> Attachment:
    """Stream an upload into the blob store, within the size limit, and add its row."""
    limit = upload_limit_bytes() if limit_bytes is None else limit_bytes
    digest = hashlib.sha256()
    size = 0

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal size
        while chunk := await upload.read(CHUNK_SIZE):
            size += len(chunk)
            if size > limit:
                raise too_large_error(limit)
            digest.update(chunk)
            yield chunk

    storage_key = f"{workspace_id}/{uuid.uuid4().hex}"
    connection = await session.connection()
    await get_storage().write(storage_key, chunks())
    attachment = Attachment(
        workspace_id=workspace_id,
        project_id=project_id,
        level_rank=level_rank,
        audience_id=audience_id,
        file_name=safe_file_name(file_name),
        content_type=safe_content_type(content_type),
        size_bytes=size,
        sha256=digest.hexdigest(),
        storage_key=storage_key,
        purpose=purpose,
        created_by_id=user_id,
        created_by_token_id=token_id,
        client_name=client_name,
        upload_batch_id=upload_batch_id,
        upload_batch_chosen=upload_batch_chosen,
    )
    session.add(attachment)
    _track_blob(session, storage_key, connection.sync_connection)
    await session.flush()
    return attachment


def _uploader_key(user_id: uuid.UUID, token_id: uuid.UUID | None) -> str:
    """Who uploads: the access token, else the person (as the files of a project show it)."""
    return f"t:{token_id}" if token_id is not None else f"u:{user_id}"


async def _upload_batch(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    token_id: uuid.UUID | None,
    requested: uuid.UUID | None,
) -> tuple[uuid.UUID, bool]:
    """The batch of a new file of a project, and whether the uploader chose it.

    A key the client chose names a batch of its own for each project and uploader (a
    person, or an access token): the same key elsewhere is another batch. Without one,
    the uploader's batch whose newest file is under :data:`BATCH_WINDOW` old, or a new
    one; the choice is made once at a time per project and uploader, until commit.
    """
    uploader = _uploader_key(user_id, token_id)
    if requested is not None:
        return uuid.uuid5(_BATCH_KEYS, f"{project_id}/{uploader}/{requested}"), True
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{project_id}/{uploader}", 0)))
    )
    same_uploader = (
        Attachment.created_by_token_id == token_id
        if token_id is not None
        else and_(Attachment.created_by_id == user_id, Attachment.created_by_token_id.is_(None))
    )
    recent = await session.scalar(
        select(Attachment.upload_batch_id)
        .where(
            Attachment.project_id == project_id,
            Attachment.purpose.in_(LISTED_PURPOSES),
            Attachment.upload_batch_id.is_not(None),
            ~Attachment.upload_batch_chosen,
            Attachment.created_at >= func.now() - BATCH_WINDOW,
            same_uploader,
        )
        .order_by(Attachment.created_at.desc(), Attachment.id.desc())
        .limit(1)
    )
    return recent or uuid.uuid4(), False


async def create_attachment(
    session: AsyncSession,
    access: ProjectAccess,
    upload: Readable,
    *,
    file_name: str | None,
    content_type: str | None,
    level_rank: int | None,
    purpose: AttachmentPurpose,
    audience_id: uuid.UUID | None = None,
    token_id: uuid.UUID | None = None,
    client_name: str | None = None,
    upload_batch_id: uuid.UUID | None = None,
    limit_bytes: int | None = None,
) -> Attachment:
    """Store an upload. ``limit_bytes`` replaces the upload limit for larger files (imports).

    ``audience_id`` limits the file to the readers of the row it is uploaded to.
    ``purpose`` says what the file is for: the files of a project list only some.
    ``token_id`` and ``client_name`` record an upload made with an access token or by an
    agent. A listed file joins an upload batch: the one ``upload_batch_id`` names for this
    project and uploader when the client chose one, else the uploader's recent one.
    """
    project = await session.get_one(Project, access.project_id)
    level = project.default_level_rank if level_rank is None else level_rank
    permissions.ensure_can_assign_level(access, level)
    await workspaces.ensure_level_exists(session, access.workspace_id, level)
    chosen = False
    if purpose in LISTED_PURPOSES:
        upload_batch_id, chosen = await _upload_batch(
            session,
            project_id=access.project_id,
            user_id=access.user_id,
            token_id=token_id,
            requested=upload_batch_id,
        )
    else:
        upload_batch_id = None
    attachment = await _store(
        session,
        upload,
        workspace_id=access.workspace_id,
        user_id=access.user_id,
        project_id=access.project_id,
        level_rank=level,
        audience_id=audience_id,
        file_name=file_name,
        content_type=content_type,
        purpose=purpose,
        token_id=token_id,
        client_name=client_name,
        upload_batch_id=upload_batch_id,
        upload_batch_chosen=chosen,
        limit_bytes=limit_bytes,
    )
    await events.emit(
        session,
        "attachment.create",
        workspace_id=access.workspace_id,
        target_type="attachment",
        target_id=attachment.id,
        metadata={
            "project_id": access.project_id,
            "level_rank": level,
            "size_bytes": attachment.size_bytes,
        },
    )
    return attachment


async def create_owned_attachment(
    session: AsyncSession,
    upload: Readable,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    file_name: str | None,
    content_type: str | None,
    limit_bytes: int | None = None,
) -> Attachment:
    """Store a file that belongs to an object of another domain instead of a project.

    It has no project and no level, so nothing that goes through the access
    scope (``get_visible``, ``list_visible``, the attachment endpoints) returns
    it. The calling domain keeps the link to its object, authorizes every read
    and serves the content with :func:`syna.storage.download.content_response`.
    ``limit_bytes`` replaces the upload limit for larger files (imports).
    """
    return await _store(
        session,
        upload,
        workspace_id=workspace_id,
        user_id=user_id,
        project_id=None,
        level_rank=None,
        file_name=file_name,
        content_type=content_type,
        purpose=AttachmentPurpose.OWNED,
        limit_bytes=limit_bytes,
    )


async def get_visible(
    session: AsyncSession,
    principal: Principal,
    attachment_id: uuid.UUID,
    *,
    lock: bool = False,
    in_trash: bool = False,
) -> tuple[Attachment, Role]:
    """The attachment and the caller's role in its project; 404 when it is out of reach.

    ``lock``, to change it: the row is locked until the transaction ends before
    the access is checked, so a change of its level or project made meanwhile
    is seen. ``in_trash`` looks for it in the trash instead, within the retention.
    """
    if lock:
        await session.execute(
            select(Attachment.id).where(Attachment.id == attachment_id).with_for_update()
        )
    scope = permissions.access_scope_cte(principal)
    row = (
        await session.execute(
            select(Attachment, scope.c.role)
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
            .where(
                Attachment.id == attachment_id,
                and_(
                    Attachment.trashed_at.is_not(None),
                    or_(
                        Attachment.trashed_at > func.now() - TRASH_RETENTION,
                        Attachment.workspace_id.in_(hold.held()),
                    ),
                )
                if in_trash
                else Attachment.trashed_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "attachment.not_found", "Attachment not found")
    return row[0], Role(row[1])


async def list_visible(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> list[Attachment]:
    scope = permissions.access_scope_cte(principal, project_id=project_id)
    rows = await session.scalars(
        select(Attachment)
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
        .where(Attachment.trashed_at.is_(None))
        .order_by(Attachment.created_at.desc())
    )
    return list(rows)


def _ensure_editor(role: Role) -> None:
    if not role.at_least(Role.EDITOR):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.role_required",
            "This action requires the editor role",
            params={"role": Role.EDITOR.value},
        )


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "attachment.not_found", "Attachment not found")


async def trash(session: AsyncSession, attachment: Attachment, role: Role) -> None:
    """Move to the trash; a file imported into a page only goes there with its page (and
    one not given its purpose yet may be one)."""
    if attachment.purpose in (None, AttachmentPurpose.IMPORT_ASSET):
        raise _not_found()
    _ensure_editor(role)
    attachment.trashed_at = func.now()
    await session.flush()
    await events.emit(
        session,
        "attachment.trash",
        workspace_id=attachment.workspace_id,
        target_type="attachment",
        target_id=attachment.id,
        metadata={"project_id": attachment.project_id},
    )


async def restore(session: AsyncSession, attachment: Attachment, role: Role) -> None:
    """Take a file of a page (from :func:`get_visible` with ``in_trash``) out of the trash.

    Only a file added to a page, by an editor: the others follow what owns them (a file in
    memory its item, an imported file or a cover its page, an image its whiteboard). Anything
    else answers as an attachment that is not there, so the trash shows only to its editors.
    """
    if attachment.purpose is not AttachmentPurpose.PAGE or not role.at_least(Role.EDITOR):
        raise _not_found()
    attachment.trashed_at = None
    await session.flush()
    await events.emit(
        session,
        "attachment.restore",
        workspace_id=attachment.workspace_id,
        target_type="attachment",
        target_id=attachment.id,
        metadata={"project_id": attachment.project_id},
    )


async def align_attachments(
    session: AsyncSession,
    attachment_ids: Collection[uuid.UUID],
    *,
    project_id: uuid.UUID,
    level_rank: int,
) -> None:
    """Put attachments in a project, at least as confidential as ``level_rank``.

    For content that owns its attachments (a whiteboard): they follow it when it
    moves to another project of the workspace or its level is raised. A level is
    never lowered here.
    """
    if not attachment_ids:
        return
    await session.execute(
        update(Attachment)
        .where(Attachment.id.in_(attachment_ids))
        .values(
            project_id=project_id,
            level_rank=func.greatest(Attachment.level_rank, level_rank),
        )
        .execution_options(synchronize_session=False)
    )


async def set_attachment_level(
    session: AsyncSession, attachment_ids: Collection[uuid.UUID], *, level_rank: int
) -> None:
    """Give attachments exactly ``level_rank``: the explicit lowering of content that owns them."""
    if not attachment_ids:
        return
    await session.execute(
        update(Attachment)
        .where(Attachment.id.in_(attachment_ids))
        .values(level_rank=level_rank)
        .execution_options(synchronize_session=False)
    )


@dataclass(frozen=True, slots=True)
class PurgeBatch:
    """One batch of :func:`purge_trashed`: the rows it looked at and deleted, and where the
    next one starts, None after the last. ``failure``: why a blob could not be deleted."""

    scanned: int
    deleted: int
    cursor: tuple[datetime, uuid.UUID] | None
    failure: Exception | None = None


async def purge_trashed(
    session: AsyncSession,
    *,
    limit: int = 20,
    after: tuple[datetime, uuid.UUID] | None = None,
) -> PurgeBatch:
    """Delete for good the attachments trashed for longer than the retention, blob first.

    Scans the expired attachments in ``(trashed_at, id)`` order after the ``after``
    cursor, at most ``limit`` and all of one workspace, so a row another worker holds
    is skipped without hiding the ones behind it: the caller commits and goes on from
    ``cursor`` until it is None. The batch is small because a legal hold waits for it,
    and the store may be slow. A row is deleted only once its blob is gone: when
    the store fails, the row stays in the trash, hidden as before, for the next
    run (deleting a blob is idempotent), and the others go all the same.
    """
    expired_before = func.now() - TRASH_RETENTION
    candidates = select(Attachment.id, Attachment.trashed_at, Attachment.workspace_id).where(
        Attachment.trashed_at < expired_before, hold.not_held(Attachment.workspace_id)
    )
    if after is not None:
        candidates = candidates.where(tuple_(Attachment.trashed_at, Attachment.id) > tuple_(*after))
    scanned = (
        await session.execute(
            candidates.order_by(Attachment.trashed_at, Attachment.id).limit(limit)
        )
    ).all()
    if not scanned:
        return PurgeBatch(scanned=0, deleted=0, cursor=None)
    workspace_id = scanned[0].workspace_id
    batch = list(takewhile(lambda row: row.workspace_id == workspace_id, scanned))
    ids = [row.id for row in batch]
    if workspace_id is not None:
        await hold.wait_for_changes(session, [workspace_id])
    last = len(batch) == len(scanned) < limit
    cursor = None if last else (batch[-1].trashed_at, batch[-1].id)
    # Deleting a cover image clears it on its page: lock those pages before the attachments,
    # the order in which a page's cover is changed, so the two never wait for each other.
    await session.execute(
        select(Page.id).where(Page.cover_attachment_id.in_(ids)).order_by(Page.id).with_for_update()
    )
    # The expiry and the hold are checked again on the rows this statement locks: a restore
    # that committed meanwhile makes the row drop out.
    expired = (
        await session.execute(
            select(Attachment.id, Attachment.storage_key)
            .where(
                Attachment.id.in_(ids),
                Attachment.trashed_at < expired_before,
                hold.not_held(Attachment.workspace_id),
            )
            .order_by(Attachment.trashed_at, Attachment.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    storage = get_storage()
    deleted: list[uuid.UUID] = []
    failure: Exception | None = None
    for attachment_id, storage_key in expired:
        try:
            await storage.delete(storage_key)
        except Exception as exc:
            failure = exc
            continue
        deleted.append(attachment_id)
    if deleted:
        await session.execute(delete(Attachment).where(Attachment.id.in_(deleted)))
    return PurgeBatch(len(batch), len(deleted), cursor, failure)


async def purge_attachments(session: AsyncSession, attachment_ids: Collection[uuid.UUID]) -> int:
    """Delete attachments for good, for the content that owns them and is itself deleted.

    The attachments are hidden at once, as trash whose time is over, and deleted
    by the ``storage.purge`` job through :func:`purge_trashed` once this
    transaction is committed: blob first, then row, so a blob the store fails to
    delete keeps its row for the next run. Returns how many were marked.
    """
    if not attachment_ids:
        return 0
    rows = (
        await session.execute(
            update(Attachment)
            .where(Attachment.id.in_(attachment_ids))
            .values(trashed_at=func.now() - TRASH_RETENTION - timedelta(seconds=1))
            .returning(Attachment.id, Attachment.workspace_id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    for row in rows:
        await events.emit(
            session,
            "attachment.purge",
            workspace_id=row.workspace_id,
            target_type="attachment",
            target_id=row.id,
        )
    if rows:
        await jobs.enqueue(session, "storage.purge")
    return len(rows)


async def usage(session: AsyncSession) -> StorageUsage:
    # One statement, so the totals and the breakdown always agree.
    per_workspace = (
        await session.execute(
            select(
                Workspace.id,
                Workspace.name,
                Workspace.kind,
                func.count(Attachment.id),
                func.coalesce(func.sum(Attachment.size_bytes), 0),
                func.coalesce(
                    func.sum(Attachment.size_bytes).filter(Attachment.trashed_at.is_not(None)), 0
                ),
            )
            .outerjoin(Attachment, Attachment.workspace_id == Workspace.id)
            .group_by(Workspace.id, Workspace.name, Workspace.kind)
            # Company workspaces first, then the personal ones, each by the space they take.
            .order_by(
                Workspace.kind == WorkspaceKind.PERSONAL,
                func.coalesce(func.sum(Attachment.size_bytes), 0).desc(),
                Workspace.name,
            )
        )
    ).all()
    disk = await get_storage().disk_usage()
    return StorageUsage(
        attachments=sum(w[3] for w in per_workspace),
        bytes=sum(w[4] for w in per_workspace),
        trashed_bytes=sum(w[5] for w in per_workspace),
        workspaces=[
            WorkspaceStorageUsage(
                workspace_id=w[0],
                name=w[1],
                kind=w[2],
                attachments=w[3],
                bytes=w[4],
                trashed_bytes=w[5],
            )
            for w in per_workspace
        ],
        disk_total_bytes=disk.total_bytes if disk else None,
        disk_free_bytes=disk.free_bytes if disk else None,
    )
