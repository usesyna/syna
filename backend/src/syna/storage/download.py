"""Serving the content of an attachment, once the caller is allowed to read it."""

import re
from collections.abc import AsyncGenerator
from typing import Protocol
from urllib.parse import quote

from fastapi import status
from fastapi.responses import StreamingResponse

from syna.errors import ApiError
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.service import DEFAULT_CONTENT_TYPE

# Shown in the browser rather than downloaded; anything else is an attachment.
INLINE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})

# Played in the page by its audio and video elements; opened on their own they are downloads.
MEDIA_TYPES = frozenset(
    {
        "video/mp4", "video/webm", "video/ogg", "video/quicktime",
        "audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/aac", "audio/ogg", "audio/webm",
        "audio/wav", "audio/x-wav", "audio/flac",
    }
)  # fmt: skip
_RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The first and last byte a ``Range`` header asks for, or None for the whole file: a
    header that is not one plain range is ignored, as the standard allows."""
    match = _RANGE.fullmatch((header or "").strip())
    if match is None or match.groups() == ("", "") or size <= 0:
        return None
    first, last = match.groups()
    if not first:
        return max(0, size - int(last)), size - 1
    start, end = int(first), min(int(last) if last else size - 1, size - 1)
    if start >= size:
        raise ApiError(
            status.HTTP_416_RANGE_NOT_SATISFIABLE,
            "attachment.range",
            "The file is shorter than the part asked for",
            headers={"Content-Range": f"bytes */{size}"},
        )
    return (start, end) if start <= end else None


async def first_bytes(chunks: AsyncGenerator[bytes], length: int) -> AsyncGenerator[bytes]:
    try:
        async for chunk in chunks:
            yield chunk[:length]
            length -= len(chunk)
            if length <= 0:
                return
    finally:
        await chunks.aclose()


class Stored(Protocol):
    """A file in the blob store: an attachment, or a file of another domain's own table."""

    storage_key: str
    file_name: str
    content_type: str
    size_bytes: int


def _content_disposition(file_name: str, inline: bool) -> str:
    fallback = file_name.encode("ascii", "ignore").decode().replace('"', "") or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


async def content_response(attachment: Stored, wanted: str | None = None) -> StreamingResponse:
    """Stream the blob with headers that keep an uploaded file from running as a page.

    ``wanted`` is the ``Range`` header of the request: players ask for a video in parts.
    """
    size = attachment.size_bytes
    part = byte_range(wanted, size)
    try:
        chunks = await get_storage().open(attachment.storage_key, part[0] if part else 0)
    except BlobNotFound as exc:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "attachment.content_missing",
            "The content of this attachment is missing from storage",
        ) from exc
    inline = attachment.content_type in INLINE_TYPES
    typed = inline or attachment.content_type in MEDIA_TYPES
    length = part[1] - part[0] + 1 if part else size
    return StreamingResponse(
        first_bytes(chunks, length) if part else chunks,
        status_code=status.HTTP_206_PARTIAL_CONTENT if part else status.HTTP_200_OK,
        media_type=attachment.content_type if typed else DEFAULT_CONTENT_TYPE,
        headers={
            **({"Content-Range": f"bytes {part[0]}-{part[1]}/{size}"} if part else {}),
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Disposition": _content_disposition(attachment.file_name, inline),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )
