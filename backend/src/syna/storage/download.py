"""Serving the content of an attachment, once the caller is allowed to read it."""

from urllib.parse import quote

from fastapi import status
from fastapi.responses import StreamingResponse

from syna.errors import ApiError
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.storage.service import DEFAULT_CONTENT_TYPE

# Shown in the browser rather than downloaded; anything else is an attachment.
INLINE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})


def _content_disposition(file_name: str, inline: bool) -> str:
    fallback = file_name.encode("ascii", "ignore").decode().replace('"', "") or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


async def content_response(attachment: Attachment) -> StreamingResponse:
    """Stream the blob with headers that keep an uploaded file from running as a page."""
    try:
        chunks = await get_storage().open(attachment.storage_key)
    except BlobNotFound as exc:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "attachment.content_missing",
            "The content of this attachment is missing from storage",
        ) from exc
    inline = attachment.content_type in INLINE_TYPES
    return StreamingResponse(
        chunks,
        media_type=attachment.content_type if inline else DEFAULT_CONTENT_TYPE,
        headers={
            "Content-Length": str(attachment.size_bytes),
            "Content-Disposition": _content_disposition(attachment.file_name, inline),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )
