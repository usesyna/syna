"""Upload an attachment into a page and its project's memory."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from io import BytesIO
from typing import Self
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from fastapi import UploadFile
from pycrdt import Doc
from pydantic import Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from syna import net, permissions
from syna.config import get_settings
from syna.databases import rows
from syna.databases.access import get_row, load_database
from syna.databases.properties import Schema
from syna.errors import ApiError
from syna.files import library
from syna.files import service as files
from syna.files.library import FileFilters, FileLens, FileState
from syna.files.schemas import FileOrigin, ProjectFileOut, ProjectFilePage, TypeGroup
from syna.mcp import clients
from syna.mcp.models import RedeemedUploadLink
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    LevelRank,
    Outcome,
    ToolError,
    _audit_write,
    _lines,
    _room_write,
    agent_revision,
    tool,
)
from syna.memory.models import MemoryItem
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import page_content
from syna.pages.models import DOCUMENT_KINDS
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms
from syna.permissions import Role
from syna.skills import service as skills
from syna.storage import service as storage
from syna.storage.download import INLINE_TYPES
from syna.workspaces.models import Project

_PUBLIC_ONLY = net.Allowlist()
_MAX_REDIRECTS = 4
_DOWNLOAD_TIMEOUT = 10
# A file sent to an upload link reaches upload_file through this, never through arguments.
STAGED_PREFIX = "syna-upload:"
LINK_SECONDS = 15 * 60


@dataclass(frozen=True)
class StagedUpload:
    nonce: uuid.UUID
    project_id: uuid.UUID
    expires_at: datetime
    upload: UploadFile

    @property
    def marker(self) -> str:
        return STAGED_PREFIX + self.nonce.hex

    async def claim(self, session: AsyncSession) -> None:
        # Check expiry against the clock that prunes claims, after any wait on the nonce.
        unexpired = await session.scalar(
            insert(RedeemedUploadLink)
            .values(id=self.nonce, expires_at=self.expires_at)
            .on_conflict_do_nothing(index_elements=[RedeemedUploadLink.id])
            .returning(RedeemedUploadLink.expires_at > func.clock_timestamp())
        )
        if unexpired is None:
            raise ApiError(409, "upload_link.used", "This upload link was used already")
        if not unexpired:
            raise ApiError(404, "upload_link.invalid", "This upload link has expired")


STAGED: ContextVar[StagedUpload | None] = ContextVar("staged_upload", default=None)


class UploadTarget(Arguments):
    page_id: Id
    property_id: str | None = Field(
        default=None,
        min_length=1,
        description="A files property id from get_database. Use the row id as page_id.",
    )
    after_block_id: str | None = Field(
        default=None, min_length=1, description="Insert after this block. Omit to append."
    )
    level_rank: LevelRank | None = Field(
        default=None, description="Confidentiality level, at least the page's level."
    )

    @model_validator(mode="after")
    def check_target(self) -> Self:
        if self.property_id is not None and self.after_block_id is not None:
            raise ValueError("Choose either property_id or after_block_id")
        return self


class UploadFileArgs(UploadTarget):
    content_base64: str | None = Field(
        default=None, description="The file as standard base64, for small files only."
    )
    filename: str | None = Field(default=None, min_length=1, description="Name for a base64 file.")
    mime_type: str | None = Field(default=None, description="Optional MIME hint for a base64 file.")
    url: str | None = Field(default=None, min_length=1, description="A public HTTP or HTTPS URL.")

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.content_base64 is None) == (self.url is None):
            raise ValueError("Provide exactly one of content_base64 or url")
        if self.url is not None and (self.filename is not None or self.mime_type is not None):
            raise ValueError("filename and mime_type apply only to content_base64")
        if self.url is None and self.filename is None:
            raise ValueError("filename is required with content_base64")
        return self


def _uploader_client(call: Call) -> str | None:
    """The client a file records as its uploader: never the name of a token, which the files of
    a project do not tell to who reads them."""
    name = call.client_name
    return None if name is not None and name == clients.clean(call.principal.token_name) else name


def _decode(content: str, limit: int) -> bytes:
    length = len(content)
    if length > 4 * ((limit + 2) // 3):
        raise storage.too_large_error(limit)
    if length % 4:
        raise ApiError(422, "request.invalid", "The file must be valid base64")
    ending = content[-2:]
    padding = len(ending) - len(ending.rstrip("="))
    if 3 * (length // 4) - padding > limit:
        raise storage.too_large_error(limit)
    try:
        return base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ApiError(422, "request.invalid", "The file must be valid base64") from exc


def _upload(data: BytesIO, size: int, name: str | None, mime_type: str | None) -> UploadFile:
    data.seek(0)
    return UploadFile(
        data,
        size=size,
        filename=storage.safe_file_name(name),
        headers=Headers({"content-type": storage.safe_content_type(mime_type)}),
    )


async def _download(url: str, limit: int) -> UploadFile:
    try:
        async with asyncio.timeout(_DOWNLOAD_TIMEOUT):
            for _ in range(_MAX_REDIRECTS + 1):
                net.check_url(url, allow=_PUBLIC_ONLY, public_http=True)
                async with (
                    net.guarded_client(
                        _PUBLIC_ONLY, timeout=5, headers={"Accept-Encoding": "identity"}
                    ) as client,
                    client.stream("GET", url) as response,
                ):
                    if response.is_redirect and (location := response.headers.get("location")):
                        url = urljoin(url, location)
                        continue
                    response.raise_for_status()
                    length = response.headers.get("content-length", "")
                    if length.isascii() and length.isdecimal() and int(length) > limit:
                        raise storage.too_large_error(limit)
                    encoding = response.headers.get("content-encoding", "identity")
                    if encoding.strip().lower() != "identity":
                        raise ApiError(
                            422, "attachment.download_failed", "The server encoded the file"
                        )
                    data = BytesIO()
                    async for chunk in response.aiter_bytes():
                        if data.tell() + len(chunk) > limit:
                            raise storage.too_large_error(limit)
                        data.write(chunk)
                    disposition = EmailMessage()
                    disposition["Content-Disposition"] = response.headers.get(
                        "content-disposition", ""
                    )
                    name = disposition.get_filename() or unquote(
                        urlsplit(url).path.rsplit("/", 1)[-1]
                    )
                    return _upload(data, data.tell(), name, response.headers.get("content-type"))
    except (httpx.TimeoutException, TimeoutError) as exc:
        raise ApiError(
            422, "attachment.download_failed", "The server took too long to answer"
        ) from exc
    except net.BlockedDestination as exc:
        raise ApiError(422, "attachment.url_not_public", "Use a public HTTP or HTTPS URL") from exc
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise ApiError(
            422, "attachment.download_failed", "Could not download from this URL"
        ) from exc
    raise ApiError(422, "attachment.download_failed", "The URL redirects too many times")


async def _upload_target(call: Call, args: UploadTarget) -> pages.PageAccess:
    if args.property_id is None:
        found = await pages.get_page(
            call.session, call.principal, args.page_id, Role.EDITOR, in_trash=False
        )
        if found.page.kind not in DOCUMENT_KINDS:
            raise ApiError(409, "page.not_text", "Only doc pages and rows hold file blocks")
    else:
        row = await get_row(call.session, call.principal, args.page_id, Role.EDITOR)
        database = await load_database(call.session, row.database_id)
        rows.require_files_property(Schema(database.properties), args.property_id)
        found = row.page_access
    permissions.ensure_can_assign_level(
        found.access, pages.project_attachment_level(found.page, args.level_rank)
    )
    return found


@tool(
    "upload_file",
    UploadFileArgs,
    target="page",
    writes=True,
    replay={
        "page_id": "page",
        "attachment_id": "attachment",
        "memory_item_id": "memory_item",
        "block_id": "part",
        "row_id": "page",
        "property_id": "part",
    },
    description=(
        "Upload a file to a page you can edit. Give either content_base64 with filename "
        "(and optionally mime_type), or a public HTTP(S) url for Syna to download. "
        "To append to a row's files cell, give its row id as page_id and the files property_id. "
        "Otherwise adds an image or file block at the end of the page or after the given block. "
        "Saves the file in the project's Files for text extraction, Search and Ask. Returns "
        "the page_id, attachment_id, memory_item_id, URL and either block_id or row_id and "
        "property_id."
    ),
    limits=lambda: (
        f"A file can be at most {get_settings().upload_max_mb} MB. content_base64 is for small "
        "files only, since it travels inside the call and a proxy in front of Syna may refuse "
        "a large one: for anything larger use create_upload_link."
    ),
)
async def upload_file(call: Call, args: UploadFileArgs) -> Outcome:
    found = await _upload_target(call, args)

    limit = storage.upload_limit_bytes()
    staged = None
    if args.url is not None and args.url.startswith(STAGED_PREFIX):
        staged = STAGED.get()
        if staged is None or staged.marker != args.url:
            raise ApiError(422, "attachment.url_not_public", "Use a public HTTP or HTTPS URL")
        upload = staged.upload
    elif args.url is not None:
        upload = await _download(args.url, limit)
    else:
        assert args.content_base64 is not None
        data = await asyncio.to_thread(_decode, args.content_base64, limit)
        upload = _upload(BytesIO(data), len(data), args.filename, args.mime_type)
        del data

    try:
        found = await pages.lock_for_content(call.session, found)
        page = found.page
        if staged is not None and staged.project_id != page.project_id:
            raise ApiError(409, "upload_link.project_changed", "The page moved to another project")
        level_rank = pages.project_attachment_level(page, args.level_rank)
        permissions.ensure_can_assign_level(found.access, level_rank)

        async def store(session: AsyncSession) -> files.StoredFile:
            [stored] = await files.upload_files(
                session,
                call.principal,
                page.project_id,
                [upload],
                level_rank=level_rank,
                audience_id=page.audience_id,
                client_name=_uploader_client(call),
                use_mime_hint=True,
            )
            return stored

        result: Outcome
        if args.property_id is not None:
            row = await get_row(call.session, call.principal, page.id, Role.EDITOR)

            async def store_for_cell() -> uuid.UUID:
                nonlocal result
                stored = await store(call.session)
                attachment = stored.attachment
                assert attachment is not None
                url = f"/api/v1/attachments/{attachment.id}/content"
                result = Outcome(
                    {
                        "attachment_id": attachment.id,
                        "memory_item_id": stored.item.id,
                        "url": url,
                        "row_id": row.id,
                        "property_id": args.property_id,
                    },
                    f"Appended attachment_id={attachment.id} to property_id={args.property_id} "
                    f"of row_id={row.id} (memory_item_id={stored.item.id}, url {url}).",
                )
                return attachment.id

            if staged is not None:
                await staged.claim(call.session)
            await rows.update_row(
                call.session, call.principal, row, file_upload=(args.property_id, store_for_cell)
            )
            await _audit_write(
                call,
                workspace_id=page.workspace_id,
                target_type="database_row",
                target_id=row.id,
                property_ids=[args.property_id],
            )
            return result

        block_id = str(uuid.uuid4())

        async def insert(session: AsyncSession, draft: Doc) -> None:
            nonlocal result
            if staged is not None:
                await staged.claim(session)
            position = None
            if args.after_block_id is not None:
                position = document.position_after(draft, args.after_block_id)
            stored = await store(session)
            attachment = stored.attachment
            assert attachment is not None
            url = f"/api/v1/attachments/{attachment.id}/content"
            image = attachment.content_type in INLINE_TYPES
            block = {
                "type": "blockContainer",
                "attrs": {"id": block_id},
                "content": [
                    {
                        "type": "image" if image else "file",
                        "attrs": {
                            "url": url,
                            "name": attachment.file_name if level_rank == page.level_rank else "",
                            "showPreview": image,
                        },
                    }
                ],
            }
            if position is None:
                document.append_content(draft, page_content([block]))
            else:
                with draft.transaction():
                    document.insert_node(*position, block)
            result = Outcome(
                {
                    "page_id": page.id,
                    "attachment_id": attachment.id,
                    "memory_item_id": stored.item.id,
                    "block_id": block_id,
                    "url": url,
                },
                f"Uploaded the file to the page in block_id={block_id} (attachment_id="
                f"{attachment.id}, memory_item_id={stored.item.id}, url {url}) and queued text "
                "extraction for project memory.",
            )

        await _room_write(
            call,
            rooms,
            page.id,
            None,
            workspace_id=page.workspace_id,
            target_type="page",
            editor_id=found.access.user_id,
            agent_revision=agent_revision(call),
            draft_change=insert,
            committed_result=lambda _: result,
        )
    except document.AnchorError as exc:
        raise ApiError(404, "page.block_not_found", str(exc)) from exc
    except DocumentTooLarge as exc:
        raise ApiError(413, "page.too_large", f"The page would be too large: {exc}") from exc
    except PageGone as exc:
        raise ApiError(404, "page.not_found", "Page not found") from exc
    finally:
        await upload.close()
    return result


class UploadLinkArgs(UploadTarget):
    page_id: Id | None = Field(
        default=None, description="The page, or the row with property_id, the file goes to."
    )
    skill_id: Id | None = Field(
        default=None,
        description="Instead of page_id, for a skill zip: a skill you can edit, whose draft "
        "the zip replaces (import_skill_zip).",
    )
    new_skill_project_id: Id | None = Field(
        default=None,
        description="Instead of page_id, for a skill zip: a project you can edit, where the "
        "zip becomes a new skill (import_skill_zip).",
    )
    filename: str = Field(min_length=1, max_length=255, description="Name of the file.")
    mime_type: str | None = Field(default=None, description="Optional MIME hint.")

    @model_validator(mode="after")
    def check_destination(self) -> Self:
        given = [self.page_id, self.skill_id, self.new_skill_project_id]
        if sum(value is not None for value in given) != 1:
            raise ValueError("Give one of page_id, skill_id or new_skill_project_id")
        if self.page_id is None and (
            self.property_id is not None
            or self.after_block_id is not None
            or self.level_rank is not None
        ):
            raise ValueError("property_id, after_block_id and level_rank are for a page")
        return self


def _signature(body: str) -> str:
    # Bumping the version prefix invalidates every outstanding link, even unexpired ones:
    # clients must request a fresh link after an upgrade that does (links live 15 minutes).
    key = get_settings().secret_key.get_secret_value().encode()
    digest = hmac.new(key, b"syna mcp upload link v2:" + body.encode(), hashlib.sha256)
    return base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")


def sign_link(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode())
    text = body.decode().rstrip("=")
    return f"{text}.{_signature(text)}"


def read_link(link: str) -> dict | None:
    """The payload of a link signed here and not expired, else None."""
    text, _, signature = link.partition(".")
    if not text or not hmac.compare_digest(signature, _signature(text)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    except (ValueError, binascii.Error):
        return None
    if not isinstance(payload, dict) or payload.get("e", 0) < time.time():
        return None
    return payload


async def _skill_import_target(call: Call, args: UploadLinkArgs) -> dict[str, object]:
    """What a link for a skill zip names: the skill whose draft it replaces, or the project
    of a new skill, both checked as the import checks them."""
    if args.skill_id is not None:
        found = await skills.get_skill(
            call.session, call.principal, args.skill_id, Role.EDITOR, in_trash=False
        )
        # The draft the link replaces: a save after the link was made is not overwritten.
        return {
            "k": "skill",
            "s": str(found.skill.id),
            "r": found.skill.draft_revision,
            "project_id": str(found.skill.project_id),
        }
    assert args.new_skill_project_id is not None
    access = await permissions.require_project_access(
        call.session, call.principal, args.new_skill_project_id, Role.EDITOR
    )
    # The level the new skill would have now: a lower default by then does not lower it.
    project = await call.session.get_one(Project, access.project_id)
    return {"k": "skill", "l": project.default_level_rank, "project_id": str(access.project_id)}


@tool(
    "create_upload_link",
    UploadLinkArgs,
    target="page",
    writes=True,
    description=(
        "Get a one-time link to upload a large local file (photos, PDFs) to a page you can edit "
        "without base64. Send the raw bytes with an HTTP PUT within 15 minutes, for example "
        "curl -sS -X PUT --data-binary @photo.jpg '<url>'. The file is added like upload_file: "
        "give the row id as page_id and its files property_id to append to a cell, or omit "
        "property_id to add a page block. Create one link per file. The PUT returns the "
        "attachment_id, memory_item_id, URL and either block_id or row_id and property_id. "
        "For a skill zip give skill_id or new_skill_project_id instead of page_id: the PUT "
        "runs import_skill_zip and returns its skill_id, as a draft to be approved in Syna."
    ),
)
async def create_upload_link(call: Call, args: UploadLinkArgs) -> Outcome:
    if call.principal.token_id is None:
        raise ToolError("upload_link.token_only", "Upload links are only for access tokens.")
    target: dict[str, object]
    if args.page_id is None:
        target = await _skill_import_target(call, args)
    else:
        found = await _upload_target(call, args)
        target = {
            "p": str(args.page_id),
            "a": args.after_block_id,
            "property_id": args.property_id,
            "l": pages.project_attachment_level(found.page, args.level_rank),
            "project_id": str(found.page.project_id),
        }
    await call.session.execute(
        delete(RedeemedUploadLink).where(RedeemedUploadLink.expires_at <= func.now())
    )
    expires = int(time.time()) + LINK_SECONDS
    link = sign_link(
        {
            "t": str(call.principal.token_id),
            "u": str(call.principal.user_id),
            "f": args.filename,
            "m": args.mime_type,
            **target,
            "c": call.client_name,
            "n": uuid.uuid4().hex,
            "e": expires,
        }
    )
    base = get_settings().public_base_url.rstrip("/")
    url = f"{base}/api/v1/mcp/uploads/{link}"
    return Outcome(
        {"upload_url": url, "method": "PUT", "expires_in_seconds": LINK_SECONDS},
        "Send the file with: curl -sS -X PUT --data-binary @<path> '" + url + "'. "
        "The link works once, for 15 minutes.",
    )


class ListFiles(Arguments):
    project_id: Id
    filter: FileLens | None = Field(
        default=None,
        description="used, unused, copies (unused duplicates), duplicates, old or large.",
    )
    type: TypeGroup | None = None
    origin: FileOrigin | None = Field(
        default=None, description="upload (in memory), page (added to a page) or import."
    )
    uploader_id: Id | None = Field(default=None, description="A person (ids: list_members).")
    agent: bool | None = Field(default=None, description="Only agents' files, or only people's.")
    query: str | None = Field(default=None, min_length=1, max_length=255, description="In names.")
    trashed: bool = Field(default=False, description="List the trash instead (editor role).")
    cursor: str | None = Field(
        default=None, min_length=1, max_length=2000, description="next_cursor of the previous call."
    )
    limit: int = Field(default=50, ge=1, le=200)


def _size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB"):
        if value < 1024 or unit == "MB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError


def _file_line(entry: ProjectFileOut) -> str:
    uploader = entry.uploader
    who = uploader.name or "unknown"
    if uploader.kind == "agent":
        owner = f"agent of {uploader.owner_name}" if uploader.owner_name else "agent"
        who = f"{uploader.client_name} ({owner})" if uploader.client_name else owner
    if entry.trash_with_page:
        usage = "with its page (imported)"
    elif entry.copy_of:
        usage = f"copy of {entry.copy_of.id}"
    elif entry.used_in.count:
        usage = f"in {entry.used_in.count} page" + ("s" if entry.used_in.count > 1 else "")
    else:
        usage = "in no page"
    parts = [who, f"{entry.created_at:%Y-%m-%d}", usage]
    if entry.trashed_at:
        parts.append(
            f"trashed {entry.trashed_at:%Y-%m-%d}, deleted for good {entry.purge_at:%Y-%m-%d}"
        )
    # What the id is: a file uploaded to memory is its memory item, a file of a page (added
    # or imported) its attachment.
    kind = "memory_item" if entry.item_id is not None else "attachment"
    return (
        f"- {entry.name} [{entry.type_group}, {_size(entry.size_bytes)}] {kind}={entry.id} · "
        + " · ".join(parts)
    )


@tool(
    "list_files",
    ListFiles,
    target="project",
    description=(
        "List the files of a project that you can read, newest first, as the Files tab does: "
        "filter by usage, type, origin, uploader or name; with trashed, the trash (editors). "
        "Each id is a memory_item (a file uploaded to memory: also works with get_memory_item) "
        "or an attachment (a file of a page); both work with trash_files and restore_files."
    ),
)
async def list_files(call: Call, args: ListFiles) -> Outcome:
    minimum = Role.EDITOR if args.trashed else Role.VIEWER
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, minimum
    )

    async def read() -> ProjectFilePage:
        return await library.list_files(
            call.session,
            call.principal,
            access.project_id,
            state=FileState.TRASH if args.trashed else FileState.LIVE,
            filters=FileFilters(
                query=args.query,
                lens=args.filter,
                types=[args.type] if args.type else (),
                origins=[args.origin] if args.origin else (),
                uploader=f"u:{args.uploader_id}" if args.uploader_id else None,
                agent=args.agent,
            ),
            cursor=args.cursor,
            limit=args.limit,
        )

    page = await read()

    async def unchanged() -> None:
        # The files are read as plain values: read again under the access as it is when the
        # answer leaves, with the copies and pages they count, or answer server.busy.
        again = await read()
        # The cursor is sealed anew on each read: only whether there is more must match.
        if again.files != page.files or (again.next_cursor is None) != (page.next_cursor is None):
            raise ToolError(
                "server.busy",
                "What this answer was made from changed while it was made: make the call again.",
            )

    call.authorization.guard(unchanged)
    lines = [_file_line(entry) for entry in page.files]
    if page.next_cursor:
        lines.append(f"(More: call again with cursor={page.next_cursor}.)")
    out = [
        {
            "id": entry.id,
            "name": entry.name,
            "kind": entry.kind,
            "origin": entry.origin,
            "type": entry.type_group,
            "size_bytes": entry.size_bytes,
            "created_at": entry.created_at,
            "pages": entry.used_in.count,
            "copy_of": entry.copy_of.id if entry.copy_of else None,
            "imported": entry.trash_with_page,
            "untrusted": True,
        }
        for entry in page.files
    ]
    return Outcome(
        {"files": out, "project_id": access.project_id, "next_cursor": page.next_cursor},
        _lines("Files:", lines, "No file here that you can read."),
    )


MAX_FILE_BATCH = 100


class FileBatch(Arguments):
    project_id: Id
    ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_FILE_BATCH,
        description="Ids of files of this project (list_files).",
    )


async def _change_files(
    call: Call, args: FileBatch, *, restore: bool
) -> tuple[list[uuid.UUID], str]:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    change = library.restore_files if restore else library.trash_files
    ids = await change(call.session, call.principal, access.project_id, args.ids)
    # Typed, as the audit log reads each kind: a file in memory is its item, a file of a
    # page its attachment.
    items = set(await call.session.scalars(select(MemoryItem.id).where(MemoryItem.id.in_(ids))))
    await _audit_write(
        call,
        workspace_id=access.workspace_id,
        target_type="project",
        target_id=access.project_id,
        item_ids=sorted(str(file_id) for file_id in ids if file_id in items),
        attachment_ids=sorted(str(file_id) for file_id in ids if file_id not in items),
    )
    return ids, "file" if len(ids) == 1 else "files"


@tool(
    "trash_files",
    FileBatch,
    target="project",
    writes=True,
    description=(
        f"Move from 1 to {MAX_FILE_BATCH} files of a project to the trash (restore_files takes "
        "them out for 30 days). Nothing is trashed unless you can edit every one of them; "
        "imported files go with their page only."
    ),
)
async def trash_files(call: Call, args: FileBatch) -> Outcome:
    ids, noun = await _change_files(call, args, restore=False)
    return Outcome(
        {"project_id": args.project_id, "file_ids": ids},
        f"Moved {len(ids)} {noun} to the trash.",
    )


@tool(
    "restore_files",
    FileBatch,
    target="project",
    writes=True,
    description=(
        f"Take from 1 to {MAX_FILE_BATCH} files of a project out of the trash (list_files with "
        "trashed lists them). Nothing is restored unless every one of them is in the trash and "
        "you can edit it."
    ),
)
async def restore_files(call: Call, args: FileBatch) -> Outcome:
    ids, noun = await _change_files(call, args, restore=True)
    return Outcome(
        {"project_id": args.project_id, "file_ids": ids},
        f"Took {len(ids)} {noun} out of the trash.",
    )


class SetFileLevel(Arguments):
    project_id: Id
    file_id: Id = Field(description="The file id from list_files, or its attachment id.")
    level_rank: LevelRank


@tool(
    "set_file_level",
    SetFileLevel,
    target="file",
    writes=True,
    description=(
        "Raise the confidentiality level of an uploaded file and its backing memory item, if any. "
        "Editors can raise files within their clearance. Derived facts follow their evidence. "
        "This tool can only raise levels."
    ),
)
async def set_file_level(call: Call, args: SetFileLevel) -> Outcome:
    file, attachment_id = await library.raise_file_level(
        call.session, call.principal, args.project_id, args.file_id, args.level_rank
    )
    await _audit_write(
        call,
        workspace_id=file.workspace_id,
        target_type="memory_item" if isinstance(file, MemoryItem) else "attachment",
        target_id=file.id,
        attachment_id=str(attachment_id),
        level_rank=args.level_rank,
    )
    return Outcome(
        {
            "file_id": file.id,
            "attachment_id": attachment_id,
            "level_rank": args.level_rank,
        },
        f"Raised file {file.id} to level {args.level_rank}.",
    )
