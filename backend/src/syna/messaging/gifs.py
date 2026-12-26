"""The GIFs of a workspace: files its people add once and pick again in the composer.

Kept as the custom emoji are (``syna.messaging.emoji``): recognized from their content, stored
as files of the workspace that no project owns, added by whom the setting ``custom_emoji``
lets add, removed by who added them or an admin. Nothing is asked of anyone outside. A client
sends one like any other file: the copy in the conversation then lives on its own.
"""

import asyncio
import io
import uuid
from typing import Annotated

from fastapi import UploadFile, status
from PIL import Image
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, limits
from syna.errors import ApiError
from syna.messaging.emoji import UploadedBytes, may_add
from syna.messaging.models import WorkspaceGif
from syna.messaging.throttle import admit
from syna.permissions import Role, WorkspaceAccess
from syna.ratelimit import RateLimiter
from syna.storage import service as storage
from syna.workspaces import hold

uploads = RateLimiter(limit=limits.GIF_UPLOADS_PER_MINUTE, window=60.0)

GifName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class GifOut(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    can_remove: bool


class GifLibrary(BaseModel):
    items: list[GifOut]
    can_add: bool


def gif_out(access: WorkspaceAccess, row: WorkspaceGif) -> GifOut:
    return GifOut(
        id=row.id,
        name=row.name,
        url=f"/api/v1/workspaces/{row.workspace_id}/gifs/{row.id}/image",
        can_remove=_may_remove(access, row),
    )


def _may_remove(access: WorkspaceAccess, row: WorkspaceGif) -> bool:
    return row.created_by_id == access.user_id or access.role.at_least(Role.ADMIN)


async def library(session: AsyncSession, access: WorkspaceAccess) -> GifLibrary:
    """All of them, the newest first."""
    rows = await session.scalars(
        select(WorkspaceGif)
        .where(WorkspaceGif.workspace_id == access.workspace_id)
        .order_by(WorkspaceGif.created_at.desc(), WorkspaceGif.id)
    )
    return GifLibrary(
        items=[gif_out(access, row) for row in rows], can_add=await may_add(session, access)
    )


async def get(session: AsyncSession, access: WorkspaceAccess, gif_id: uuid.UUID) -> WorkspaceGif:
    row = await session.scalar(
        select(WorkspaceGif).where(
            WorkspaceGif.id == gif_id, WorkspaceGif.workspace_id == access.workspace_id
        )
    )
    if row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "gif.not_found", "GIF not found")
    return row


def _invalid(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, code, detail, params=params)


def _frames(data: bytes) -> tuple[int, int, int] | None:
    """The width, height and number of frames of a whole GIF, read from its blocks without
    decoding it. A frame that leaves the screen widens it. None for anything else."""

    def number(at: int) -> int:
        return int.from_bytes(data[at : at + 2], "little")

    def table(flags: int) -> int:
        return 3 << ((flags & 7) + 1) if flags & 0x80 else 0

    if data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    try:
        width, height, frames = number(6), number(8), 0
        at = 13 + table(data[10])
        while (block := data[at]) != 0x3B:
            if block == 0x2C:
                frames += 1
                width = max(width, number(at + 1) + number(at + 5))
                height = max(height, number(at + 3) + number(at + 7))
                at += 11 + table(data[at + 9])
            elif block == 0x21:
                at += 2
            else:
                return None
            while size := data[at]:
                at += size + 1
            at += 1
    except IndexError:
        return None
    return (width, height, frames) if width and height and frames else None


def _decodes(data: bytes, frames: int) -> bool:
    """Whether every frame holds a picture. Only for a GIF whose size is known to be fine."""
    try:
        with Image.open(io.BytesIO(data), formats=["GIF"]) as image:
            for index in range(frames):
                image.seek(index)
                image.load()
    except (EOFError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    return True


async def _check(data: bytes) -> None:
    # Millions of tiny blocks fit in one file: never on the loop.
    found = await asyncio.to_thread(_frames, data)
    if found is None:
        raise _invalid("gif.invalid", "This file is not a GIF")
    width, height, frames = found
    if max(width, height) > limits.GIF_MAX_PIXELS:
        raise _invalid(
            "gif.too_many_pixels",
            f"A GIF is at most {limits.GIF_MAX_PIXELS} pixels on each side",
            max=limits.GIF_MAX_PIXELS,
        )
    if width * height * frames > limits.GIF_MAX_DECODED_PIXELS:
        raise _invalid("gif.too_long", "This GIF has too many frames for its size")
    if not await asyncio.to_thread(_decodes, data, frames):
        raise _invalid("gif.invalid", "This file is not a GIF")


async def add(
    session: AsyncSession, access: WorkspaceAccess, name: str, upload: UploadFile
) -> WorkspaceGif:
    if not await may_add(session, access):
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "gif.not_allowed", "Only admins add GIFs in this workspace"
        )
    admit(uploads, access.user_id)
    data = await upload.read(limits.GIF_MAX_BYTES + 1)
    if len(data) > limits.GIF_MAX_BYTES:
        megabytes = limits.GIF_MAX_BYTES // 1024**2
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "gif.too_large",
            f"A GIF is at most {megabytes} MB",
            params={"limit_mb": megabytes},
        )
    await _check(data)
    # Those who add at the same time count one after the other.
    key = f"gifs:{access.workspace_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    kept = await session.scalar(
        select(func.count()).where(WorkspaceGif.workspace_id == access.workspace_id)
    )
    if (kept or 0) >= limits.GIFS_PER_WORKSPACE:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "gif.too_many",
            f"A workspace has at most {limits.GIFS_PER_WORKSPACE} GIFs: remove some first",
            params={"max": limits.GIFS_PER_WORKSPACE},
        )
    attachment = await storage.create_owned_attachment(
        session,
        UploadedBytes(data),
        workspace_id=access.workspace_id,
        user_id=access.user_id,
        file_name="library.gif",
        content_type="image/gif",
    )
    row = WorkspaceGif(
        workspace_id=access.workspace_id,
        name=name,
        attachment_id=attachment.id,
        created_by_id=access.user_id,
    )
    session.add(row)
    await session.flush()
    await _emit(session, access, row, "create")
    return row


async def remove(session: AsyncSession, access: WorkspaceAccess, row: WorkspaceGif) -> None:
    if not _may_remove(access, row):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "gif.not_yours",
            "Only who added a GIF or an admin removes it",
        )
    await hold.ensure_not_held(session, access.workspace_id)
    attachment_id = row.attachment_id
    await session.delete(row)
    await session.flush()
    await storage.purge_attachments(session, [attachment_id])
    await _emit(session, access, row, "delete")


async def _emit(
    session: AsyncSession, access: WorkspaceAccess, row: WorkspaceGif, action: str
) -> None:
    await events.emit(
        session,
        f"workspace_gif.{action}",
        workspace_id=access.workspace_id,
        target_type="workspace_gif",
        target_id=row.id,
        metadata={"name": row.name},
    )
