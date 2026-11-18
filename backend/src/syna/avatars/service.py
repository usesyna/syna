"""Setting, removing and serving a person's profile photo."""

import struct
import uuid

from fastapi import UploadFile, status
from fastapi.responses import Response
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, permissions, realtime
from syna.auth.models import User
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.limits import AVATAR_MAX_BYTES, AVATAR_MAX_PIXELS, AVATAR_UPLOADS_PER_MINUTE
from syna.messaging.emoji import image_type
from syna.permissions import Principal
from syna.ratelimit import RateLimiter
from syna.storage.backend import BlobNotFound, get_storage

# Photos set per person, in the memory of the API process like the other limits.
uploads = RateLimiter(limit=AVATAR_UPLOADS_PER_MINUTE, window=60.0)

FOLDER = "avatars"
CONTENT_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
# The JPEG markers that start a frame and carry its size (not DHT, JPG, DAC).
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """``(width, height)`` of a JPEG, from the headers of its segments up to the frame."""
    if data[:3] != b"\xff\xd8\xff":
        return None
    index = 2
    while index + 4 <= len(data):
        if data[index] != 0xFF:
            return None
        marker = data[index + 1]
        if marker == 0xFF:
            index += 1
            continue
        if marker in _JPEG_FRAMES:
            if index + 9 > len(data):
                return None
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            return width, height
        if marker in (0xD9, 0xDA):
            # The end, or the compressed data: no frame header came before it.
            return None
        length = int.from_bytes(data[index + 2 : index + 4], "big")
        if length < 2:
            return None
        index += 2 + length
    return None


def photo_type(data: bytes) -> tuple[str, int, int] | None:
    """``(extension, width, height)`` of a PNG, JPEG or WebP image; never GIF or SVG."""
    found = image_type(data)
    if found is not None:
        content_type, width, height = found
        extension = content_type.rpartition("/")[2]
        return (extension, width, height) if extension in CONTENT_TYPES else None
    size = jpeg_size(data)
    return ("jpeg", *size) if size is not None else None


def _invalid(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, code, detail, params=params)


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "avatar.not_found", "Photo not found")


def _workspaces_of(person_id: uuid.UUID) -> Select:
    """``SELECT workspace_id, ...`` for every workspace where the person's membership gives
    access, whatever they signed in with: who sees them there is decided by the credential
    of each viewer, not by the person's own session."""
    return permissions.workspace_scope(
        Principal(user_id=person_id, two_step_verified=True), guests=True
    )


async def _announce(session: AsyncSession, user: User) -> None:
    """Tell the people who see the person, the person included, about the photo; a stream
    whose session does not satisfy a workspace's two-step requirement gets none of it."""
    data = {"user_id": user.id, "avatar_url": user.avatar_url}
    workspaces = _workspaces_of(user.id).subquery()
    for workspace_id in await session.scalars(select(workspaces.c.workspace_id)):
        await realtime.publish_ephemeral(
            session, "avatar.changed", data, realtime.to_person(workspace_id, user.id)
        )


async def _forget(session: AsyncSession, user: User) -> None:
    """Delete the stored photo once the transaction that replaced it is committed."""
    if user.avatar_key is not None:
        await jobs.enqueue(session, "avatars.delete", key=user.avatar_key)


async def set_photo(session: AsyncSession, user_id: uuid.UUID, upload: UploadFile) -> User:
    """Store the photo and commit; the file is deleted again when the change fails."""
    wait = uploads.hit(str(user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "avatar.rate_limited",
            "Too many photos in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    data = await upload.read(AVATAR_MAX_BYTES + 1)
    if len(data) > AVATAR_MAX_BYTES:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "avatar.too_large",
            f"A photo is at most {AVATAR_MAX_BYTES // 1024} KB",
            params={"limit_kb": AVATAR_MAX_BYTES // 1024},
        )
    found = photo_type(data)
    if found is None:
        raise _invalid("avatar.invalid_image", "A photo is a PNG, JPEG or WebP image")
    extension, width, height = found
    if not (0 < width <= AVATAR_MAX_PIXELS and 0 < height <= AVATAR_MAX_PIXELS):
        raise _invalid(
            "avatar.too_many_pixels",
            f"A photo is at most {AVATAR_MAX_PIXELS} pixels on each side",
            max=AVATAR_MAX_PIXELS,
        )
    user = await session.get_one(User, user_id, with_for_update=True)
    key = f"{FOLDER}/{user_id}/{uuid.uuid4().hex}-{extension}"

    async def chunks():
        yield data

    await get_storage().write(key, chunks())
    committing = False
    try:
        await _forget(session, user)
        user.avatar_key = key
        await session.flush()
        await events.emit(session, "user.set_avatar", target_type="user", target_id=user.id)
        await _announce(session, user)
        committing = True
        await session.commit()
    except BaseException:
        # Nothing records the new file once the change is rolled back; a commit that
        # failed may still have taken effect, so the database is asked first.
        if not committing or not await _recorded(user_id, key):
            await get_storage().delete(key)
        raise
    return user


async def _recorded(user_id: uuid.UUID, key: str) -> bool:
    """Whether ``key`` is the person's photo, read in a transaction of its own. When that
    cannot be told it counts as recorded: an unused file is better than a lost photo."""
    try:
        async with SessionLocal() as fresh:
            return await fresh.scalar(select(User.avatar_key).where(User.id == user_id)) == key
    except Exception:
        return True


async def remove_photo(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get_one(User, user_id, with_for_update=True)
    if user.avatar_key is None:
        return user
    await _forget(session, user)
    user.avatar_key = None
    await session.flush()
    await events.emit(session, "user.remove_avatar", target_type="user", target_id=user.id)
    await _announce(session, user)
    return user


async def _on_deactivate(session: AsyncSession, event: events.Event) -> None:
    """A deactivated account leaves no photo behind."""
    if event.target_id is not None:
        await remove_photo(session, uuid.UUID(str(event.target_id)))


events.subscribe(_on_deactivate, actions=("user.deactivate",))


async def sees(session: AsyncSession, viewer: Principal, person_id: uuid.UUID) -> bool:
    """Whether the viewer sees the person: the rule of presence and status, in one of the
    person's workspaces (a deactivated account or a suspended member is in none) that the
    viewer's own credential reaches."""
    viewer_id = viewer.user_id
    if viewer_id == person_id:
        return True
    theirs = _workspaces_of(person_id).subquery()
    mine = permissions.workspace_scope(viewer, guests=True).subquery()
    shared = await session.scalars(
        select(theirs.c.workspace_id).where(theirs.c.workspace_id.in_(select(mine.c.workspace_id)))
    )
    for workspace_id in shared.all():
        seeing = await realtime.resolve(
            session, realtime.to_person(workspace_id, person_id), [viewer_id]
        )
        if viewer_id in seeing:
            return True
    return False


def _matches(if_none_match: str | None, etag: str) -> bool:
    """``If-None-Match`` compared weakly (RFC 9110): ``*``, or a tag equal once a ``W/``
    prefix is set aside, as a proxy may have weakened it."""
    tags = {tag.strip().removeprefix("W/") for tag in (if_none_match or "").split(",")}
    return "*" in tags or etag.removeprefix("W/") in tags


async def photo_response(
    session: AsyncSession, viewer: Principal, person_id: uuid.UUID, if_none_match: str | None
) -> Response:
    """The photo, or 304 when the browser holds this version: only once the viewer is known
    to see the person, so a kept copy is never confirmed to someone who lost access."""
    user = await session.get(User, person_id)
    if user is None or user.avatar_key is None or not await sees(session, viewer, person_id):
        raise _not_found()
    key = user.avatar_key
    version, _, extension = key.rpartition("/")[2].partition("-")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        # Kept privately but asked again at every use, so the check above runs each time.
        "Cache-Control": "private, no-cache",
        "ETag": f'"{version}"',
    }
    if _matches(if_none_match, headers["ETag"]):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    try:
        chunks = await get_storage().open(key)
    except BlobNotFound as exc:
        raise _not_found() from exc
    data = b"".join([chunk async for chunk in chunks])
    return Response(
        data,
        media_type=CONTENT_TYPES[extension],
        headers={"Content-Disposition": "inline", **headers},
    )
