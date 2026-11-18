"""The caller's own profile photo, and the photo of a person the caller sees."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.avatars import service
from syna.db import SessionDep
from syna.errors import responses

router = APIRouter()


class AvatarOut(BaseModel):
    avatar_url: str | None = Field(
        description="Where the caller's photo is served, with its version; null for initials."
    )


# Like the person's meeting link: their own, from a browser session only.


@router.put("/auth/me/avatar", tags=["auth"], responses=responses(413, 422, 429))
async def set_my_avatar(
    image: Annotated[UploadFile, File(description="A PNG, JPEG or WebP image.")],
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AvatarOut:
    """Set the caller's profile photo: PNG, JPEG or WebP, recognized from its content, at
    most 512 KB and 1024 pixels on each side. The web app sends a square 512 x 512 crop."""
    user = await service.set_photo(session, principal.user_id, image)
    await session.commit()
    return AvatarOut(avatar_url=user.avatar_url)


@router.delete("/auth/me/avatar", tags=["auth"])
async def remove_my_avatar(principal: SessionPrincipalDep, session: SessionDep) -> AvatarOut:
    """Remove the caller's profile photo: their initials are drawn again."""
    user = await service.remove_photo(session, principal.user_id)
    await session.commit()
    return AvatarOut(avatar_url=user.avatar_url)


@router.get(
    "/users/{user_id}/avatar",
    tags=["auth"],
    response_class=Response,
    responses={
        200: {"content": {t: {} for t in service.CONTENT_TYPES.values()}},
        **responses(404),
    },
)
async def get_user_avatar(
    user_id: uuid.UUID,
    request: Request,
    principal: SessionPrincipalDep,
    session: SessionDep,
    # Only part of the address: a new photo has a new one.
    v: Annotated[str | None, Query(max_length=64, description="The photo's version.")] = None,
) -> Response:
    """The person's profile photo, for whoever sees them: the members of a workspace they
    share, and a guest only the people of conversations the guest can read now. Anyone else,
    and a person without a photo, gets the same 404."""
    return await service.photo_response(
        session, principal, user_id, request.headers.get("if-none-match")
    )


allow_guests(set_my_avatar, remove_my_avatar, get_user_avatar)
