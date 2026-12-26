"""The library of GIFs of a workspace. Guests have no part in it."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.responses import StreamingResponse

from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import gifs
from syna.messaging.emoji import picture_response
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]


@router.get("/workspaces/{workspace_id}/gifs")
async def list_gifs(access: AsMember, session: SessionDep) -> gifs.GifLibrary:
    """The GIFs people of the workspace added, the newest first."""
    return await gifs.library(session, access)


@router.post(
    "/workspaces/{workspace_id}/gifs",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 413, 422, 429),
)
async def add_gif(
    access: AsMember,
    session: SessionDep,
    name: Annotated[gifs.GifName, Form(description="The words that find it.")],
    image: Annotated[UploadFile, File(description="A GIF file.")],
) -> gifs.GifOut:
    row = await gifs.add(session, access, name, image)
    await session.commit()
    return gifs.gif_out(access, row)


@router.get(
    "/workspaces/{workspace_id}/gifs/{gif_id}/image",
    response_class=StreamingResponse,
    responses={200: {"content": {"image/gif": {}}}, **responses(404)},
)
async def get_gif_image(
    gif_id: uuid.UUID, access: AsMember, session: SessionDep
) -> StreamingResponse:
    row = await gifs.get(session, access, gif_id)
    return await picture_response(session, row.attachment_id, "library.gif")


@router.delete(
    "/workspaces/{workspace_id}/gifs/{gif_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def remove_gif(gif_id: uuid.UUID, access: AsMember, session: SessionDep) -> None:
    """Remove it from the library (who added it, or an admin). Messages keep their copy."""
    await gifs.remove(session, access, await gifs.get(session, access, gif_id))
    await session.commit()
