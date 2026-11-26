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
from email.message import EmailMessage
from io import BytesIO
from typing import Self
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from fastapi import UploadFile
from pycrdt import Doc
from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from syna import net, permissions
from syna.config import get_settings
from syna.errors import ApiError
from syna.files import service as files
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    LevelRank,
    Outcome,
    ToolError,
    _agent_label,
    _room_write,
    revision_agent,
    tool,
)
from syna.pages import document
from syna.pages import service as pages
from syna.pages.markdown import page_content
from syna.pages.models import DOCUMENT_KINDS
from syna.pages.realtime import DocumentTooLarge, PageGone, rooms
from syna.permissions import Role
from syna.storage import service as storage
from syna.storage.download import INLINE_TYPES

_PUBLIC_ONLY = net.Allowlist()
_MAX_REDIRECTS = 4
_DOWNLOAD_TIMEOUT = 10
# A file sent to an upload link reaches upload_file through this, never through arguments.
STAGED_PREFIX = "syna-upload:"
STAGED: ContextVar[tuple[str, UploadFile] | None] = ContextVar("staged_upload", default=None)
LINK_SECONDS = 15 * 60


class UploadFileArgs(Arguments):
    page_id: Id
    content_base64: str | None = Field(default=None, description="The file as standard base64.")
    filename: str | None = Field(default=None, min_length=1, description="Name for a base64 file.")
    mime_type: str | None = Field(default=None, description="Optional MIME hint for a base64 file.")
    url: str | None = Field(default=None, min_length=1, description="A public HTTP or HTTPS URL.")
    after_block_id: str | None = Field(
        default=None, min_length=1, description="Insert after this block. Omit to append."
    )
    level_rank: LevelRank | None = Field(
        default=None, description="Confidentiality level, at least the page's level."
    )

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.content_base64 is None) == (self.url is None):
            raise ValueError("Provide exactly one of content_base64 or url")
        if self.url is not None and (self.filename is not None or self.mime_type is not None):
            raise ValueError("filename and mime_type apply only to content_base64")
        if self.url is None and self.filename is None:
            raise ValueError("filename is required with content_base64")
        return self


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


@tool(
    "upload_file",
    UploadFileArgs,
    target="page",
    writes=True,
    description=(
        "Upload a file to a page you can edit. Give either content_base64 with filename "
        "(and optionally mime_type), or a public HTTP(S) url for Syna to download. "
        "Adds an image or file block at the end of the page, or after the block you specify, and "
        "saves the file in the project's Files for text extraction, Search and Ask. "
        "Returns the attachment, memory item and block ids and the file's Syna URL."
    ),
)
async def upload_file(call: Call, args: UploadFileArgs) -> Outcome:
    found = await pages.get_page(
        call.session, call.principal, args.page_id, Role.EDITOR, in_trash=False
    )
    if found.page.kind not in DOCUMENT_KINDS:
        raise ApiError(409, "page.not_text", "Only doc pages and rows hold file blocks")
    permissions.ensure_can_assign_level(
        found.access, pages.project_attachment_level(found.page, args.level_rank)
    )

    limit = storage.upload_limit_bytes()
    if args.url is not None and args.url.startswith(STAGED_PREFIX):
        staged = STAGED.get()
        if staged is None or staged[0] != args.url:
            raise ApiError(422, "attachment.url_not_public", "Use a public HTTP or HTTPS URL")
        upload = staged[1]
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
        level_rank = pages.project_attachment_level(page, args.level_rank)
        permissions.ensure_can_assign_level(found.access, level_rank)
        block_id = str(uuid.uuid4())
        result: Outcome

        async def insert(session: AsyncSession, draft: Doc) -> None:
            nonlocal result
            position = None
            if args.after_block_id is not None:
                position = document.position_after(draft, args.after_block_id)
            [stored] = await files.upload_files(
                session,
                call.principal,
                page.project_id,
                [upload],
                level_rank=level_rank,
                client_name=call.client_name,
                use_mime_hint=True,
            )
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
            agent_revision=pages.AgentRevision(revision_agent(call), _agent_label(call)),
            draft_change=insert,
            committed_result=lambda: result,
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


class UploadLinkArgs(Arguments):
    page_id: Id
    filename: str = Field(min_length=1, max_length=255, description="Name of the file.")
    mime_type: str | None = Field(default=None, description="Optional MIME hint.")
    after_block_id: str | None = Field(
        default=None, min_length=1, description="Insert after this block. Omit to append."
    )
    level_rank: LevelRank | None = Field(
        default=None, description="Confidentiality level, at least the page's level."
    )


def _signature(body: str) -> str:
    key = get_settings().secret_key.get_secret_value().encode()
    digest = hmac.new(key, b"syna mcp upload link v1:" + body.encode(), hashlib.sha256)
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


@tool(
    "create_upload_link",
    UploadLinkArgs,
    target="page",
    writes=True,
    description=(
        "Get a one-time link to upload a large local file (photos, PDFs) to a page you can edit "
        "without base64. Send the raw bytes with an HTTP PUT within 15 minutes, for example "
        "curl -sS -X PUT --data-binary @photo.jpg '<url>'. The file is added like upload_file: "
        "an image or file block at the end of the page or after the block you specify, and saved "
        "in the project's Files. The PUT answers with the attachment, memory item and block ids."
    ),
)
async def create_upload_link(call: Call, args: UploadLinkArgs) -> Outcome:
    if call.principal.token_id is None:
        raise ToolError("upload_link.token_only", "Upload links are only for access tokens.")
    found = await pages.get_page(
        call.session, call.principal, args.page_id, Role.EDITOR, in_trash=False
    )
    if found.page.kind not in DOCUMENT_KINDS:
        raise ApiError(409, "page.not_text", "Only doc pages and rows hold file blocks")
    permissions.ensure_can_assign_level(
        found.access, pages.project_attachment_level(found.page, args.level_rank)
    )
    expires = int(time.time()) + LINK_SECONDS
    link = sign_link(
        {
            "t": str(call.principal.token_id),
            "u": str(call.principal.user_id),
            "p": str(args.page_id),
            "f": args.filename,
            "m": args.mime_type,
            "a": args.after_block_id,
            "l": args.level_rank,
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
