"""Custom emoji of a workspace: a name like ``:party-parrot:`` and a small image.

* Names are lowercase letters, digits, ``-``, ``_`` and ``+``, unique in the
  workspace, and never one of the standard set (the names of the Unicode emoji
  and the usual short codes), so ``:thumbsup:`` always means the same thing.
* Images are PNG, GIF or WebP, recognized from their content, at most
  :data:`~syna.limits.EMOJI_MAX_BYTES` and :data:`~syna.limits.EMOJI_MAX_PIXELS`
  on each side. They are stored through ``syna.storage`` as files of the
  workspace that no project owns, and served only to its members and guests.
* A workspace has at most ``SYNA_CUSTOM_EMOJI_MAX_PER_WORKSPACE`` (409
  ``emoji.too_many``), and a person adds at most
  :data:`~syna.limits.EMOJI_UPLOADS_PER_MINUTE` a minute (429 ``emoji.rate_limited``).
* Who adds them follows the workspace setting ``custom_emoji`` (``everyone``,
  the default, or ``admins``); guests use them but never add any. The person
  who added one, or an admin, removes it: messages then show the name as text,
  and reactions with it keep the name without the image.
* In a message, ``:name:`` is plain text that clients render with the list of
  the workspace. A reaction ``:name:`` is linked to the custom emoji of that
  name (``MessageReaction.custom_emoji_id``), or stays text when there is none.
"""

import re
import struct
import unicodedata
import uuid
from functools import lru_cache

from fastapi import UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.config import get_settings
from syna.errors import ApiError, raise_on_unique
from syna.limits import EMOJI_MAX_BYTES, EMOJI_MAX_PIXELS, EMOJI_UPLOADS_PER_MINUTE
from syna.messaging.models import CustomEmoji
from syna.permissions import Role, WorkspaceAccess
from syna.ratelimit import RateLimiter
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.workspaces import hold
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import Workspace

# Additions per person, in the memory of the API process like the other limits.
uploads = RateLimiter(limit=EMOJI_UPLOADS_PER_MINUTE, window=60.0)

NAME = re.compile(r"^[a-z0-9][a-z0-9_+-]{0,47}$")
SHORT_CODE = re.compile(r"^:([a-z0-9][a-z0-9_+-]{0,47}):$")

# Short codes of the usual pickers that the Unicode names do not give.
_ALIASES = [
    "+1",
    "-1",
    "thumbsup",
    "thumbsdown",
    "ok",
    "ok_hand",
    "smile",
    "smiley",
    "grin",
    "joy",
    "laughing",
    "satisfied",
    "wink",
    "blush",
    "heart",
    "hearts",
    "broken_heart",
    "tada",
    "fire",
    "star",
    "star2",
    "sparkles",
    "zap",
    "boom",
    "clap",
    "wave",
    "raised_hands",
    "pray",
    "muscle",
    "eyes",
    "thinking",
    "thinking_face",
    "shrug",
    "facepalm",
    "sob",
    "cry",
    "sweat_smile",
    "rofl",
    "slightly_smiling_face",
    "upside_down_face",
    "sunglasses",
    "heart_eyes",
    "kissing_heart",
    "stuck_out_tongue",
    "sleeping",
    "sleepy",
    "rage",
    "angry",
    "scream",
    "skull",
    "poop",
    "hankey",
    "ghost",
    "robot",
    "alien",
    "rocket",
    "white_check_mark",
    "heavy_check_mark",
    "x",
    "warning",
    "question",
    "exclamation",
    "bulb",
    "memo",
    "pushpin",
    "calendar",
    "bell",
    "lock",
    "key",
    "moneybag",
    "gift",
    "trophy",
    "medal",
    "coffee",
    "beer",
    "beers",
    "pizza",
    "cake",
    "cookie",
    "apple",
    "sun",
    "sunny",
    "cloud",
    "rain",
    "umbrella",
    "snowflake",
    "rainbow",
    "earth_americas",
    "dog",
    "cat",
    "unicorn",
    "parrot",
    "party",
    "partying_face",
    "party_popper",
    "confetti_ball",
    "balloon",
    "100",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "zero",
    "keycap_ten",
    "check",
    "heavy_plus_sign",
    "heavy_minus_sign",
    "arrow_up",
    "arrow_down",
    "arrow_left",
    "arrow_right",
    "point_up",
    "point_down",
    "point_left",
    "point_right",
]


@lru_cache(maxsize=1)
def standard_names() -> frozenset[str]:
    """The names of the standard set, as short codes would write them."""
    names = set(_ALIASES)
    for start, end in ((0x2190, 0x2BFF), (0x1F000, 0x1FAFF)):
        for code in range(start, end + 1):
            name = unicodedata.name(chr(code), "")
            if name:
                words = name.lower().replace("'", "").split()
                names.add("_".join(words))
                names.add("-".join(words))
    return frozenset(names)


class CustomEmojiOut(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    created_by_id: uuid.UUID | None
    created_at: str


def emoji_out(row: CustomEmoji) -> CustomEmojiOut:
    return CustomEmojiOut(
        id=row.id,
        name=row.name,
        url=f"/api/v1/workspaces/{row.workspace_id}/emoji/{row.id}/image",
        created_by_id=row.created_by_id,
        created_at=row.created_at.isoformat(),
    )


def _invalid(code: str, detail: str, **params: object) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, code, detail, params=params)


def image_type(data: bytes) -> tuple[str, int, int] | None:
    """``(content type, width, height)`` of a PNG, GIF or WebP image, from its bytes."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return "image/png", width, height
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        width, height = struct.unpack("<HH", data[6:10])
        return "image/gif", width, height
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            width = 1 + int.from_bytes(data[24:27], "little")
            height = 1 + int.from_bytes(data[27:30], "little")
            return "image/webp", width, height
        if chunk == b"VP8L" and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            return "image/webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            width, height = struct.unpack("<HH", data[26:30])
            return "image/webp", width & 0x3FFF, height & 0x3FFF
    return None


class UploadedBytes:
    """The upload, already read, for ``syna.storage``."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        if size < 0:
            chunk, self._data = self._data, b""
        else:
            chunk, self._data = self._data[:size], self._data[size:]
        return chunk


async def list_emoji(session: AsyncSession, workspace_id: uuid.UUID) -> list[CustomEmojiOut]:
    rows = await session.scalars(
        select(CustomEmoji)
        .where(CustomEmoji.workspace_id == workspace_id)
        .order_by(CustomEmoji.name)
    )
    return [emoji_out(row) for row in rows]


async def may_add(session: AsyncSession, access: WorkspaceAccess) -> bool:
    """Whether this person adds pictures for everyone: the setting ``custom_emoji`` says who."""
    workspace = await session.get_one(Workspace, access.workspace_id)
    who = workspace_settings.get_settings(workspace).custom_emoji
    return access.role.at_least(Role.ADMIN if who == "admins" else Role.VIEWER)


async def add_emoji(
    session: AsyncSession, access: WorkspaceAccess, name: str, upload: UploadFile
) -> CustomEmoji:
    if not await may_add(session, access):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "emoji.not_allowed",
            "Only admins add custom emoji in this workspace"
            if access.role is not Role.GUEST
            else "Guests use custom emoji but do not add them",
        )
    wait = uploads.hit(str(access.user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "emoji.rate_limited",
            "Too many emoji added in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    ceiling = get_settings().custom_emoji_max_per_workspace
    count = await session.scalar(
        select(func.count()).where(CustomEmoji.workspace_id == access.workspace_id)
    )
    if (count or 0) >= ceiling:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "emoji.too_many",
            f"A workspace has at most {ceiling} custom emoji: remove some first",
            params={"max": ceiling},
        )
    name = name.strip().strip(":").lower()
    if not NAME.fullmatch(name):
        raise _invalid(
            "emoji.invalid_name",
            "A name has up to 48 lowercase letters, digits, dashes, underscores or plus signs",
        )
    if name in standard_names():
        raise _invalid("emoji.standard_name", "This name belongs to a standard emoji")
    data = await upload.read(EMOJI_MAX_BYTES + 1)
    if len(data) > EMOJI_MAX_BYTES:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "emoji.too_large",
            f"An emoji image is at most {EMOJI_MAX_BYTES // 1024} KB",
            params={"limit_kb": EMOJI_MAX_BYTES // 1024},
        )
    found = image_type(data)
    if found is None:
        raise _invalid("emoji.invalid_image", "An emoji image is a PNG, GIF or WebP image")
    content_type, width, height = found
    if not (0 < width <= EMOJI_MAX_PIXELS and 0 < height <= EMOJI_MAX_PIXELS):
        raise _invalid(
            "emoji.too_many_pixels",
            f"An emoji image is at most {EMOJI_MAX_PIXELS} pixels on each side",
            max=EMOJI_MAX_PIXELS,
        )
    taken = await session.scalar(
        select(CustomEmoji.id).where(
            CustomEmoji.workspace_id == access.workspace_id, CustomEmoji.name == name
        )
    )

    def name_taken() -> ApiError:
        return ApiError(
            status.HTTP_409_CONFLICT, "emoji.name_taken", "A custom emoji has this name"
        )

    if taken is not None:
        raise name_taken()
    extension = content_type.rpartition("/")[2]
    attachment = await storage.create_owned_attachment(
        session,
        UploadedBytes(data),
        workspace_id=access.workspace_id,
        user_id=access.user_id,
        file_name=f"{name}.{extension}",
        content_type=content_type,
    )
    row = CustomEmoji(
        workspace_id=access.workspace_id,
        name=name,
        attachment_id=attachment.id,
        created_by_id=access.user_id,
    )
    session.add(row)
    with raise_on_unique({"uq_custom_emoji_workspace_id_name": name_taken}):
        await session.flush()
    await events.emit(
        session,
        "custom_emoji.create",
        workspace_id=access.workspace_id,
        target_type="custom_emoji",
        target_id=row.id,
        metadata={"name": name},
    )
    return row


async def get_emoji(
    session: AsyncSession, workspace_id: uuid.UUID, emoji_id: uuid.UUID
) -> CustomEmoji:
    row = await session.scalar(
        select(CustomEmoji).where(
            CustomEmoji.id == emoji_id, CustomEmoji.workspace_id == workspace_id
        )
    )
    if row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "emoji.not_found", "Custom emoji not found")
    return row


async def remove_emoji(session: AsyncSession, access: WorkspaceAccess, row: CustomEmoji) -> None:
    if row.created_by_id != access.user_id and not access.role.at_least(Role.ADMIN):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "emoji.not_yours",
            "Only who added a custom emoji or an admin removes it",
        )
    await hold.ensure_not_held(session, access.workspace_id)
    attachment_id = row.attachment_id
    await session.delete(row)
    await session.flush()
    await storage.purge_attachments(session, [attachment_id])
    await events.emit(
        session,
        "custom_emoji.delete",
        workspace_id=access.workspace_id,
        target_type="custom_emoji",
        target_id=row.id,
        metadata={"name": row.name, "own": row.created_by_id == access.user_id},
    )


async def image_response(session: AsyncSession, row: CustomEmoji) -> StreamingResponse:
    return await picture_response(session, row.attachment_id, row.name)


async def picture_response(
    session: AsyncSession, attachment_id: uuid.UUID, file_name: str
) -> StreamingResponse:
    """A picture of the workspace, for its members. ``file_name`` is plain ASCII."""
    attachment = await session.get_one(Attachment, attachment_id)
    try:
        chunks = await get_storage().open(attachment.storage_key)
    except BlobNotFound as exc:
        raise ApiError(
            status.HTTP_404_NOT_FOUND, "emoji.not_found", "This picture is gone"
        ) from exc
    return StreamingResponse(
        chunks,
        media_type=attachment.content_type,
        headers={
            "Content-Length": str(attachment.size_bytes),
            "Content-Disposition": f'inline; filename="{file_name}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            # The address names one image that never changes: a new one gets a new id.
            "Cache-Control": "private, max-age=31536000, immutable",
        },
    )


async def reaction_emoji(
    session: AsyncSession, workspace_id: uuid.UUID, emoji: str
) -> uuid.UUID | None:
    """The custom emoji a reaction ``:name:`` stands for, if the workspace has one by that
    name; otherwise the reaction is the name as text."""
    match = SHORT_CODE.fullmatch(emoji)
    if match is None:
        return None
    return await session.scalar(
        select(CustomEmoji.id).where(
            CustomEmoji.workspace_id == workspace_id, CustomEmoji.name == match.group(1)
        )
    )
