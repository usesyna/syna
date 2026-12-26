"""The GIFs of a workspace: files its people add once and pick again in the composer.

Kept as the custom emoji are (``syna.messaging.emoji``): recognized from their content, stored
as files of the workspace that no project owns, added by whom the setting ``custom_emoji``
lets add, removed by who added them or an admin. Nothing is asked of anyone outside. A client
sends one like any other file: the copy in the conversation then lives on its own.
"""

import uuid
from typing import Annotated

from fastapi import UploadFile, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, limits
from syna.errors import ApiError
from syna.messaging.emoji import UploadedBytes, image_type, may_add
from syna.messaging.models import WorkspaceGif
from syna.messaging.throttle import admit
from syna.permissions import Role, WorkspaceAccess
from syna.ratelimit import RateLimiter
from syna.storage import service as storage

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


async def add(
    session: AsyncSession, access: WorkspaceAccess, name: str, upload: UploadFile
) -> WorkspaceGif:
    if not await may_add(session, access):
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "gif.not_allowed", "Only admins add GIFs in this workspace"
        )
    admit(uploads, access.user_id)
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
    data = await upload.read(limits.GIF_MAX_BYTES + 1)
    if len(data) > limits.GIF_MAX_BYTES:
        megabytes = limits.GIF_MAX_BYTES // 1024**2
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "gif.too_large",
            f"A GIF is at most {megabytes} MB",
            params={"limit_mb": megabytes},
        )
    found = image_type(data)
    if found is None or found[0] != "image/gif":
        raise _invalid("gif.invalid", "This file is not a GIF")
    if not all(0 < side <= limits.GIF_MAX_PIXELS for side in found[1:]):
        raise _invalid(
            "gif.too_many_pixels",
            f"A GIF is at most {limits.GIF_MAX_PIXELS} pixels on each side",
            max=limits.GIF_MAX_PIXELS,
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
