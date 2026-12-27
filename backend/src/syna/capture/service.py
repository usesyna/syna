"""Quick capture: the inbox, reading the page behind a URL, filing, and capture tokens.

Functions flush; the caller commits. Every function takes the owner: a capture
is reached only by the person who made it.
"""

import asyncio
import enum
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import quote, urljoin

import httpx
from fastapi import UploadFile, status
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from syna import events, jobs, limits, net, permissions
from syna.auth.models import User
from syna.capture import mail
from syna.capture.extract import MAX_TEXT_CHARS, Readable, TooComplex, readable
from syna.capture.models import (
    Capture,
    CaptureAddress,
    CaptureFile,
    CaptureReceipt,
    CaptureToken,
    FetchState,
)
from syna.config import get_settings
from syna.errors import ApiError
from syna.files import service as files
from syna.files.extract import detect
from syna.memory import service as memory
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import page_content, paragraph_block
from syna.pages.models import PageKind
from syna.permissions import Principal, Role
from syna.ratelimit import RateLimiter
from syna.security import attempt_digest, hash_token, new_token
from syna.storage.backend import get_storage
from syna.storage.download import INLINE_TYPES
from syna.storage.service import (
    DEFAULT_CONTENT_TYPE,
    safe_content_type,
    safe_file_name,
    too_large_error,
    upload_limit_bytes,
    write_blob,
    write_upload,
)

CAPTURE_TOKEN_PREFIX = "syna_cap_"
CLIENT_NAME = "capture"

MAX_PAGE_BYTES = 2 * 1024 * 1024
# Largest request body of the capture routes (`main.BODY_LIMITS`): room for the longest
# selection, note, title and link, escaped.
MAX_BODY_BYTES = 1024 * 1024
# Each read of the site, and the whole fetch: connection, redirects and body.
FETCH_TIMEOUT = 10.0
FETCH_DEADLINE = 20.0
# Runs of the job for one capture; after the last one it fails for good.
MAX_FETCH_ATTEMPTS = 3
MAX_PENDING_FETCHES = limits.CAPTURE_PENDING_FETCHES_PER_PERSON
MAX_REDIRECTS = 5
# A pending fetch older than this is queued again by the sweeper, unless its job runs.
STALE_FETCH = timedelta(minutes=10)
# A fetch still pending after this long (a worker stopped in the middle) fails for good.
GIVE_UP_FETCH = timedelta(hours=1)
# How long an inbox remembers a mail or an attempt it took, to keep it once. The app stops
# sending again by itself what waits for 30 days: well before.
RECEIPT_TTL = timedelta(days=60)
_LAST_USED_RESOLUTION = timedelta(minutes=1)
_HTML_TYPES = ("text/html", "application/xhtml+xml")
_TEXT_TYPES = ("text/plain",)
# Captured pages are on the public internet: no operator allowlist applies.
_PUBLIC_ONLY = net.Allowlist()
_FETCH_TASK = "capture.fetch_page"
_PURGE_TASK = "capture.purge_files"
_GAVE_UP = "The page could not be read after several attempts: only the link was kept"

# Captures a person adds per hour, counted in the memory of the API process.
hourly_limiter = RateLimiter(limits.CAPTURES_PER_HOUR_PER_PERSON, 3600.0)


class FileAs(enum.StrEnum):
    NOTE = "note"
    PAGE = "page"


@dataclass(frozen=True, slots=True)
class Filed:
    file_as: FileAs
    project_id: uuid.UUID
    item_id: uuid.UUID | None = None
    page_id: uuid.UUID | None = None


class FetchFailed(Exception):
    """The page cannot be read; the message says why, in plain language."""


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "capture.not_found", "Capture not found")


def display_title(capture: Capture) -> str | None:
    return capture.title or capture.page_title or capture.url


# --- The inbox --------------------------------------------------------------


def _count_capture(owner_id: uuid.UUID) -> None:
    """Count a capture or a new reading against the hourly limit of its owner."""
    wait = hourly_limiter.hit(str(owner_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "capture.rate_limited",
            f"You added more than {hourly_limiter.limit} captures in the last hour: "
            "try again later",
            params={"retry_after": wait, "limit": hourly_limiter.limit},
            headers={"Retry-After": str(wait)},
        )


async def _ensure_room_to_fetch(session: AsyncSession, owner_id: uuid.UUID) -> None:
    """At most :data:`MAX_PENDING_FETCHES` pages being read for one person at a time."""
    # One request of a person at a time: the count holds under concurrency.
    await session.execute(select(User.id).where(User.id == owner_id).with_for_update())
    pending = await session.scalar(
        select(func.count()).where(
            Capture.owner_id == owner_id, Capture.fetch_state == FetchState.PENDING
        )
    )
    if pending >= MAX_PENDING_FETCHES:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "capture.too_many_pending",
            f"{MAX_PENDING_FETCHES} pages are already being read for you: wait until some are done",
            params={"limit": MAX_PENDING_FETCHES},
        )


async def _queue_fetch(session: AsyncSession, capture: Capture) -> None:
    capture.fetch_state = FetchState.PENDING
    capture.fetch_requested_at = datetime.now(UTC)
    capture.fetch_error = None
    capture.fetch_attempts = 0
    await session.flush()
    await jobs.enqueue(
        session, _FETCH_TASK, capture_id=capture.id, idempotency_key=f"{_FETCH_TASK}:{capture.id}"
    )


async def has_receipt(session: AsyncSession, owner_id: uuid.UUID, key: str) -> bool:
    """Whether the inbox already took this message or attempt; old receipts go."""
    await session.execute(
        delete(CaptureReceipt).where(
            CaptureReceipt.owner_id == owner_id,
            CaptureReceipt.created_at < datetime.now(UTC) - RECEIPT_TTL,
        )
    )
    found = await session.scalar(
        select(CaptureReceipt.id).where(
            CaptureReceipt.owner_id == owner_id, CaptureReceipt.message_key == key
        )
    )
    return found is not None


def _content_digest(upload: UploadFile) -> str:
    upload.file.seek(0)
    digest = hashlib.file_digest(upload.file, "sha256").hexdigest()
    upload.file.seek(0)
    return digest


async def _earlier_attempt(
    session: AsyncSession, owner_id: uuid.UUID, key: str, digest: str
) -> Capture | None:
    """The capture an attempt already made; 409 when it was made of something else. Two
    requests with the same one wait for each other until the transaction ends."""
    lock = f"capture.attempt:{owner_id}:{key}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock, 0))))
    if not await has_receipt(session, owner_id, key):
        return None
    capture, taken = (
        await session.execute(
            select(Capture, CaptureReceipt.digest)
            .select_from(CaptureReceipt)
            .outerjoin(Capture, CaptureReceipt.capture_id == Capture.id)
            .where(CaptureReceipt.owner_id == owner_id, CaptureReceipt.message_key == key)
        )
    ).one()
    if taken != digest:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "capture.attempt_reused",
            "This attempt_id already captured something else",
        )
    if capture is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "capture.already_taken",
            "This was already captured, then filed or deleted",
        )
    return capture


def total_limit_mb() -> int:
    """How much the files of one capture may weigh together."""
    return max(limits.CAPTURE_TOTAL_MB, get_settings().upload_max_mb)


async def create_capture(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    url: str | None,
    title: str | None,
    selection: str | None,
    note: str | None,
    client_name: str | None,
    attempt_id: uuid.UUID | None = None,
    uploads: Sequence[UploadFile] = (),
) -> Capture:
    """Drop something into the owner's inbox. A URL without selected text is read later.

    Sent again with the same ``attempt_id``, it is there once. The files follow the rules of
    any upload: their number and size, and a type read from what they hold.
    """
    if len(uploads) > limits.CAPTURE_FILES:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "capture.too_many_files",
            f"Add at most {limits.CAPTURE_FILES} files at a time",
            params={"limit": limits.CAPTURE_FILES},
        )
    if any(upload.size is not None and upload.size > upload_limit_bytes() for upload in uploads):
        raise too_large_error()
    if sum(upload.size or 0 for upload in uploads) > total_limit_mb() * limits.MB:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "capture.too_large",
            f"The files are larger than {total_limit_mb()} MB together",
            params={"limit_mb": total_limit_mb()},
        )
    if not (url or title or selection or note or uploads):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "capture.empty",
            "Give at least a link, some text, a title, a note or a file",
        )
    key = digest = None
    if attempt_id is not None:
        key = f"attempt:{attempt_id}"
        files = [
            (upload.filename, await asyncio.to_thread(_content_digest, upload))
            for upload in uploads
        ]
        digest = attempt_digest(attempt_id, url, title, selection, note, files)
        earlier = await _earlier_attempt(session, owner_id, key, digest)
        if earlier is not None:
            return earlier
    if url and not selection:
        await _ensure_room_to_fetch(session, owner_id)
    _count_capture(owner_id)
    capture = Capture(
        owner_id=owner_id,
        url=url,
        title=title,
        selection=selection,
        note=note,
        client_name=client_name,
    )
    session.add(capture)
    await session.flush()
    if key is not None:
        session.add(
            CaptureReceipt(owner_id=owner_id, message_key=key, capture_id=capture.id, digest=digest)
        )
    for upload in uploads:
        await _add_upload(session, capture, upload)
    if url and not selection:
        await _queue_fetch(session, capture)
    return capture


async def list_inbox(session: AsyncSession, owner_id: uuid.UUID) -> list[Capture]:
    rows = await session.scalars(
        select(Capture)
        .where(Capture.owner_id == owner_id)
        .order_by(Capture.created_at.desc(), Capture.id)
    )
    return list(rows)


async def get_capture(
    session: AsyncSession, owner_id: uuid.UUID, capture_id: uuid.UUID, *, lock: bool = False
) -> Capture:
    stmt = select(Capture).where(Capture.id == capture_id, Capture.owner_id == owner_id)
    if lock:
        stmt = stmt.with_for_update()
    capture = await session.scalar(stmt)
    if capture is None:
        raise _not_found()
    return capture


async def update_capture(session: AsyncSession, capture: Capture, changes: dict) -> Capture:
    for name in ("title", "selection", "note"):
        if name in changes:
            setattr(capture, name, changes[name])
    await session.flush()
    return capture


async def discard(session: AsyncSession, capture: Capture) -> None:
    """Remove a capture; the blobs of its files go once the removal is committed."""
    keys = list(
        await session.scalars(
            select(CaptureFile.storage_key).where(CaptureFile.capture_id == capture.id)
        )
    )
    await session.delete(capture)
    await session.flush()
    if keys:
        await jobs.enqueue(session, _PURGE_TASK, keys=keys)


async def refetch(session: AsyncSession, capture: Capture) -> Capture:
    """Read the page again, after a failure."""
    if capture.url is None:
        raise ApiError(
            status.HTTP_409_CONFLICT, "capture.no_url", "This capture has no link to read"
        )
    if capture.fetch_state is not FetchState.PENDING:
        await _ensure_room_to_fetch(session, capture.owner_id)
        _count_capture(capture.owner_id)
        await _queue_fetch(session, capture)
    return capture


# --- Reading the page -------------------------------------------------------


def _decode(body: bytes, charset: str | None) -> str:
    try:
        return body.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


async def fetch_page(url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> Readable:
    """Read a public web page through ``syna.net``; raises :class:`FetchFailed`.

    Redirects are followed by hand, at most :data:`MAX_REDIRECTS`, and every
    address is checked again. Only HTML and plain text up to
    :data:`MAX_PAGE_BYTES` are read, all within :data:`FETCH_DEADLINE`. The
    page is taken apart in a thread, away from the other jobs of the worker.
    ``transport`` replaces the guarded one in tests.
    """
    try:
        async with asyncio.timeout(FETCH_DEADLINE):
            text, content_type = await _download(url, transport)
    except TimeoutError as exc:
        raise FetchFailed("The site took too long to answer") from exc
    if content_type in _TEXT_TYPES:
        return Readable(title=None, text=text[:MAX_TEXT_CHARS])
    try:
        return await asyncio.to_thread(readable, text)
    except TooComplex as exc:
        raise FetchFailed("This page is too complex to read: only the link was kept") from exc


async def _download(url: str, transport: httpx.AsyncBaseTransport | None) -> tuple[str, str]:
    async with httpx.AsyncClient(
        transport=transport or net.guarded_transport(_PUBLIC_ONLY),
        follow_redirects=False,
        trust_env=False,
        timeout=FETCH_TIMEOUT,
        headers={"Accept": "text/html,application/xhtml+xml,text/plain;q=0.8"},
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                # Plain http too: the address rules are the same, checked again on connect.
                net.check_url(current, allow=_PUBLIC_ONLY, public_http=True)
                async with client.stream("GET", current) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchFailed("The site redirected without saying where")
                        current = urljoin(current, location)
                        continue
                    return await _read(response)
            except net.BlockedDestination as exc:
                raise FetchFailed(f"The page cannot be read: {exc}") from exc
            except httpx.TimeoutException as exc:
                raise FetchFailed("The site took too long to answer") from exc
            except httpx.HTTPError as exc:
                raise FetchFailed("The site could not be reached") from exc
        raise FetchFailed("The site redirects too many times")


async def _read(response: httpx.Response) -> tuple[str, str]:
    """The decoded body of a page and its content type."""
    if response.status_code != 200:
        raise FetchFailed(f"The site answered with an error ({response.status_code})")
    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in _HTML_TYPES + _TEXT_TYPES:
        raise FetchFailed(
            "The link is not a web page"
            + (f" ({content_type})" if content_type else "")
            + ": only the link was kept"
        )
    limit_mb = MAX_PAGE_BYTES // 2**20
    too_large = FetchFailed(f"The page is larger than {limit_mb} MB: only the link was kept")
    length = response.headers.get("content-length", "")
    if length.isascii() and length.isdigit() and int(length) > MAX_PAGE_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > MAX_PAGE_BYTES:
            raise too_large
    return _decode(bytes(body), response.charset_encoding), content_type


async def run_fetch(
    session: AsyncSession,
    capture_id: uuid.UUID,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FetchState | None:
    """Read the page of a pending capture and store its title and text. The caller commits.

    Each run is counted and committed before the site is asked, so that a run
    that never ends (a worker stopped in the middle) still counts: after
    :data:`MAX_FETCH_ATTEMPTS` the capture fails for good.
    """
    capture = await session.get(Capture, capture_id, with_for_update=True)
    if capture is None or capture.fetch_state is not FetchState.PENDING or capture.url is None:
        return None
    if capture.fetch_attempts >= MAX_FETCH_ATTEMPTS:
        capture.fetch_state, capture.fetch_error = FetchState.FAILED, _GAVE_UP
        await session.flush()
        return capture.fetch_state
    capture.fetch_attempts += 1
    url = capture.url
    # No transaction stays open while the site answers.
    await session.commit()
    try:
        page = await fetch_page(url, transport=transport)
    except FetchFailed as exc:
        page, error = None, str(exc)
    else:
        error = None
    capture = await session.get(Capture, capture_id, with_for_update=True, populate_existing=True)
    if capture is None or capture.fetch_state is not FetchState.PENDING:
        return None
    if page is None:
        capture.fetch_state, capture.fetch_error = FetchState.FAILED, error
    else:
        capture.fetch_state = FetchState.DONE
        capture.page_title, capture.page_text = page.title, page.text
    await session.flush()
    return capture.fetch_state


# The job of a capture waiting or running: its key is the idempotency key it was queued with.
_JOB_ALIVE = text(
    "SELECT 1 FROM procrastinate_jobs WHERE queueing_lock = :prefix || captures.id::text "
    "AND status IN ('todo', 'doing')"
).bindparams(prefix=f"{_FETCH_TASK}:")


async def give_up_stalled(session: AsyncSession) -> None:
    """Fail the fetches pending for far too long: a run stopped and will not finish."""
    await session.execute(
        update(Capture)
        .where(
            Capture.fetch_state == FetchState.PENDING,
            Capture.fetch_requested_at < datetime.now(UTC) - GIVE_UP_FETCH,
        )
        .values(fetch_state=FetchState.FAILED, fetch_error=_GAVE_UP)
    )


async def stale_fetches(session: AsyncSession, *, limit: int = 500) -> list[uuid.UUID]:
    """Pending fetches to queue again: older than :data:`STALE_FETCH`, with attempts left
    and no job waiting or running for them."""
    rows = await session.scalars(
        select(Capture.id)
        .where(
            Capture.fetch_state == FetchState.PENDING,
            Capture.fetch_requested_at < datetime.now(UTC) - STALE_FETCH,
            Capture.fetch_attempts < MAX_FETCH_ATTEMPTS,
            ~func.exists(_JOB_ALIVE),
        )
        .limit(limit)
    )
    return list(rows)


async def requeue(session: AsyncSession, capture_ids: Sequence[uuid.UUID]) -> None:
    for capture_id in capture_ids:
        await jobs.enqueue(
            session,
            _FETCH_TASK,
            capture_id=capture_id,
            idempotency_key=f"{_FETCH_TASK}:{capture_id}",
        )


# --- Filing -----------------------------------------------------------------


def _paragraphs(capture: Capture) -> list[str]:
    """What the capture holds, as plain paragraphs: note, link, selection, page text."""
    parts: list[str] = []
    if capture.note:
        parts.extend(capture.note.splitlines())
    if capture.url:
        parts.append(f"Source: {capture.url}")
    text = capture.selection or capture.page_text
    if text:
        parts.extend(text.splitlines())
    return [part for part in parts if part.strip()]


def _note_body(capture: Capture) -> str:
    sections = []
    if capture.note:
        sections.append(capture.note.strip())
    if capture.selection:
        sections.append("\n".join(f"> {line}" for line in capture.selection.strip().splitlines()))
    elif capture.page_text:
        sections.append(capture.page_text.strip())
    return "\n\n".join(sections)


async def file_capture(
    session: AsyncSession,
    principal: Principal,
    capture: Capture,
    *,
    project_id: uuid.UUID,
    file_as: FileAs,
    level_rank: int | None,
    parent_page_id: uuid.UUID | None,
) -> Filed:
    """Turn a capture into a note of the memory or a page of a project, then remove it.

    The usual rules of the project apply: the editor role, a level within the
    caller's clearance (the project default when none is given).
    """
    attached = await files_of(session, [capture.id])
    named = [file.file_name for file in attached.get(capture.id, [])]
    title = display_title(capture) or next(iter(named), "Captured")
    if file_as is FileAs.NOTE:
        item = await memory.create_note(
            session,
            principal,
            project_id=project_id,
            title=title,
            body=_note_body(capture),
            level_rank=level_rank,
            url=capture.url,
            client_name=CLIENT_NAME,
        )
        filed = Filed(file_as, project_id, item_id=item.id)
        workspace_id, target_type, target_id = item.workspace_id, "memory_item", item.id
        level = item.level_rank
    else:
        access = await permissions.require_project_access(
            session, principal, project_id, Role.EDITOR
        )
        page = await pages.create_page(
            session,
            principal,
            access,
            title=title[:255],
            kind=PageKind.DOC,
            icon=None,
            parent_id=parent_page_id,
            level_rank=level_rank,
        )
        doc = document.load(None)
        document.replace_content(
            doc, page_content([paragraph_block(text) for text in _paragraphs(capture)])
        )
        text, snapshot = document.derive(doc)
        await pages.store_content(
            session,
            page.id,
            state=doc.get_update(),
            text=text,
            snapshot=snapshot,
            editor_id=principal.user_id,
        )
        filed = Filed(file_as, project_id, page_id=page.id)
        workspace_id, target_type, target_id = page.workspace_id, "page", page.id
        level = page.level_rank
    if attached.get(capture.id):
        # Its files join the project next to it, at its level.
        await files.upload_files(
            session,
            principal,
            project_id,
            [await _upload(file) for file in attached[capture.id]],
            level_rank=level,
            client_name=CLIENT_NAME,
            use_mime_hint=True,
        )
    await events.emit(
        session,
        "capture.file",
        workspace_id=workspace_id,
        target_type=target_type,
        target_id=target_id,
        metadata={"project_id": project_id, "file_as": file_as},
    )
    await discard(session, capture)
    return filed


# --- Files of a capture -----------------------------------------------------


async def files_of(
    session: AsyncSession, capture_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CaptureFile]]:
    rows = await session.scalars(
        select(CaptureFile)
        .where(CaptureFile.capture_id.in_(capture_ids))
        .order_by(CaptureFile.created_at, CaptureFile.id)
    )
    found: dict[uuid.UUID, list[CaptureFile]] = {}
    for row in rows:
        found.setdefault(row.capture_id, []).append(row)
    return found


async def get_file(
    session: AsyncSession, owner_id: uuid.UUID, capture_id: uuid.UUID, file_id: uuid.UUID
) -> CaptureFile:
    found = await session.scalar(
        select(CaptureFile)
        .join(Capture, Capture.id == CaptureFile.capture_id)
        .where(
            CaptureFile.id == file_id,
            CaptureFile.capture_id == capture_id,
            Capture.owner_id == owner_id,
        )
    )
    if found is None:
        raise _not_found()
    return found


def _storage_key(capture: Capture) -> str:
    return f"captures/{capture.owner_id}/{uuid.uuid4().hex}"


async def add_file(session: AsyncSession, capture: Capture, file: mail.MailFile) -> None:
    """Keep a file of a mail with its capture, in the blob store."""
    key = _storage_key(capture)
    await write_blob(session, key, file.data)
    await _add_row(session, capture, file.name, file.content_type, len(file.data), key)


async def _add_upload(session: AsyncSession, capture: Capture, upload: UploadFile) -> None:
    """Keep a file its person added, with the type its content says."""
    name = safe_file_name(upload.filename)
    head = await upload.read(8192)
    await upload.seek(0)
    _, content_type = detect(head, name)
    if content_type == DEFAULT_CONTENT_TYPE:
        # Audio and video, as the client calls them: never something a page would show.
        said = safe_content_type(upload.content_type)
        content_type = content_type if said in INLINE_TYPES else said
    key = _storage_key(capture)
    size = await write_upload(session, key, upload)
    await _add_row(session, capture, name, content_type, size, key)


async def _add_row(
    session: AsyncSession, capture: Capture, name: str, content_type: str, size: int, key: str
) -> None:
    session.add(
        CaptureFile(
            capture_id=capture.id,
            file_name=name,
            content_type=content_type,
            size_bytes=size,
            storage_key=key,
            # Of its own moment, not of the transaction: they are listed as they were added.
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()


async def _upload(file: CaptureFile) -> UploadFile:
    data = bytearray()
    async for chunk in await get_storage().open(file.storage_key):
        data += chunk
    return UploadFile(
        BytesIO(bytes(data)),
        size=len(data),
        filename=file.file_name,
        headers=Headers({"content-type": file.content_type}),
    )


async def purge_files(keys: Sequence[str]) -> None:
    """Delete the blobs of the files of removed captures."""
    storage = get_storage()
    for key in keys:
        await storage.delete(key)


# --- Capture addresses ------------------------------------------------------


def mail_domain() -> str | None:
    domain = (get_settings().capture_mail_domain or "").strip().lower().removeprefix("@")
    return domain or None


async def get_address(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
) -> CaptureAddress | None:
    owner = (
        CaptureAddress.user_id == user_id
        if user_id is not None
        else CaptureAddress.connection_id == connection_id
    )
    return await session.scalar(select(CaptureAddress).where(owner).with_for_update())


async def renew_address(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
) -> CaptureAddress:
    """Give a person or a connection a new capture address; the old one stops at once."""
    if mail_domain() is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "capture.mail_off",
            "Capture by e-mail is not set up on this instance",
        )
    address = await get_address(session, user_id=user_id, connection_id=connection_id)
    if address is None:
        address = CaptureAddress(user_id=user_id, connection_id=connection_id)
        session.add(address)
    address.token = mail.new_token()
    address.last_used_at = None
    await session.flush()
    await events.emit(
        session,
        "capture_address.renew",
        workspace_id=workspace_id,
        target_type="capture_address",
        target_id=address.id,
        metadata={"connection_id": connection_id} if connection_id else {},
    )
    return address


def address_of(address: CaptureAddress | None) -> str | None:
    domain = mail_domain()
    if address is None or domain is None:
        return None
    return mail.address(address.token, domain)


# --- Capture tokens ---------------------------------------------------------


async def list_tokens(session: AsyncSession, user_id: uuid.UUID) -> list[CaptureToken]:
    rows = await session.scalars(
        select(CaptureToken)
        .where(CaptureToken.user_id == user_id)
        .order_by(CaptureToken.created_at.desc(), CaptureToken.id)
    )
    return list(rows)


async def create_token(
    session: AsyncSession, user_id: uuid.UUID, name: str
) -> tuple[CaptureToken, str]:
    """A new capture token and its plain value, which is not stored."""
    value = new_token(CAPTURE_TOKEN_PREFIX)
    token = CaptureToken(user_id=user_id, name=name, token_hash=hash_token(value))
    session.add(token)
    await session.flush()
    await events.emit(
        session,
        "capture_token.create",
        target_type="capture_token",
        target_id=token.id,
        metadata={"name": name},
    )
    return token, value


async def delete_token(session: AsyncSession, user_id: uuid.UUID, token_id: uuid.UUID) -> None:
    token = await session.scalar(
        select(CaptureToken).where(CaptureToken.id == token_id, CaptureToken.user_id == user_id)
    )
    if token is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "capture_token.not_found", "Token not found")
    await session.delete(token)
    await session.flush()
    await events.emit(
        session,
        "capture_token.revoke",
        target_type="capture_token",
        target_id=token_id,
        metadata={"name": token.name},
    )


async def _on_deactivate(session: AsyncSession, event: events.Event) -> None:
    """Deactivating an account revokes its tokens: capture tokens too."""
    if event.target_id is not None:
        await session.execute(
            delete(CaptureToken).where(CaptureToken.user_id == uuid.UUID(event.target_id))
        )


events.subscribe(_on_deactivate, actions=["user.deactivate"])


async def user_for_token(session: AsyncSession, value: str) -> uuid.UUID | None:
    """The active owner of a capture token, recording its use."""
    token = await session.scalar(
        select(CaptureToken)
        .join(User, User.id == CaptureToken.user_id)
        .where(CaptureToken.token_hash == hash_token(value), User.is_active)
    )
    if token is None:
        return None
    now = datetime.now(UTC)
    if token.last_used_at is None or now - token.last_used_at > _LAST_USED_RESOLUTION:
        token.last_used_at = now
        await session.flush()
    return token.user_id


# --- Bookmarklet ------------------------------------------------------------


def capture_page_url() -> str:
    """The page of the web app that receives a capture from the bookmarklet."""
    return get_settings().public_base_url.rstrip("/") + "/capture/new"


def bookmarklet() -> str:
    """A bookmarklet opening the capture page of this instance with the current page.

    It sends nothing by itself: the capture page, on the instance's own origin,
    posts with the person's session once they confirm.
    """
    target = capture_page_url()
    script = (
        "(function(){var d=document,w=window,"
        "s=String(w.getSelection?w.getSelection():'').slice(0,4000);"
        f"w.open('{target}?url='+encodeURIComponent(location.href)"
        "+'&title='+encodeURIComponent(d.title)+'&text='+encodeURIComponent(s),"
        "'syna_capture','width=520,height=640');})();"
    )
    return "javascript:" + quote(script, safe="(){}[];,=+.'!?:/&|_-")
