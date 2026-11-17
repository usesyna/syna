"""Custom emoji of a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.responses import StreamingResponse

from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import emoji
from syna.messaging.emoji import CustomEmojiOut
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()

# Members and guests: guests use custom emoji but never add one.
AsReader = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]
AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]


@router.get("/workspaces/{workspace_id}/emoji")
async def list_custom_emoji(access: AsReader, session: SessionDep) -> list[CustomEmojiOut]:
    """The custom emoji of the workspace, for the picker, by name."""
    return await emoji.list_emoji(session, access.workspace_id)


@router.post(
    "/workspaces/{workspace_id}/emoji",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 413, 422, 429),
)
async def add_custom_emoji(
    access: AsMember,
    session: SessionDep,
    name: Annotated[str, Form(max_length=64, description="Like `party-parrot`.")],
    image: Annotated[UploadFile, File(description="PNG, GIF or WebP, small and square.")],
) -> CustomEmojiOut:
    row = await emoji.add_emoji(session, access, name, image)
    await session.commit()
    return emoji.emoji_out(row)


@router.get(
    "/workspaces/{workspace_id}/emoji/{emoji_id}/image",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"image/png": {}, "image/gif": {}, "image/webp": {}}},
        **responses(404),
    },
)
async def get_custom_emoji_image(
    emoji_id: uuid.UUID, access: AsReader, session: SessionDep
) -> StreamingResponse:
    return await emoji.image_response(
        session, await emoji.get_emoji(session, access.workspace_id, emoji_id)
    )


@router.delete(
    "/workspaces/{workspace_id}/emoji/{emoji_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def remove_custom_emoji(emoji_id: uuid.UUID, access: AsMember, session: SessionDep) -> None:
    """Remove it (who added it, or an admin). Messages and reactions keep the name as text."""
    await emoji.remove_emoji(
        session, access, await emoji.get_emoji(session, access.workspace_id, emoji_id)
    )
    await session.commit()
