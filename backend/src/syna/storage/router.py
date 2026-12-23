"""Attachments: upload into a project, list, read, download and trash."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Header, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.pages import service as pages
from syna.permissions import ProjectAccess, Role, require_project_role
from syna.storage import service
from syna.storage.download import INLINE_TYPES, content_response
from syna.storage.models import AttachmentPurpose

__all__ = ["INLINE_TYPES", "router"]

router = APIRouter(tags=["attachments"])

# Room for the multipart envelope around the file.
_MULTIPART_OVERHEAD = 64 * 1024


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    file_name: str
    content_type: str
    size_bytes: int
    sha256: str
    created_by_id: uuid.UUID | None
    created_at: datetime


def _reject_oversized_body(request: Request) -> None:
    """Refuse early when the client announces a body that cannot fit the limit."""
    length = request.headers.get("content-length")
    if (
        length
        and length.isascii()
        and length.isdigit()
        and int(length) > service.upload_limit_bytes() + (_MULTIPART_OVERHEAD)
    ):
        raise service.too_large_error()


@router.post(
    "/projects/{project_id}/attachments",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_reject_oversized_body)],
    responses=responses(413),
)
async def upload_attachment(
    file: UploadFile,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    session: SessionDep,
    principal: PrincipalDep,
    page_id: Annotated[uuid.UUID | None, Form()] = None,
    level_rank: Annotated[
        int | None, Form(ge=0, description="Defaults to the project's default level.")
    ] = None,
) -> AttachmentOut:
    """Upload a file into a project, at a level within the caller's clearance."""
    audience_id = None
    if page_id is not None:
        found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
        found = await pages.lock_for_content(session, found)
        if found.page.project_id != access.project_id:
            raise ApiError(404, "page.not_found", "Page not found")
        level_rank = pages.project_attachment_level(found.page, level_rank)
        audience_id = found.page.audience_id
    attachment = await service.create_attachment(
        session,
        access,
        file,
        file_name=file.filename,
        content_type=file.content_type,
        level_rank=level_rank,
        purpose=AttachmentPurpose.PAGE,
        audience_id=audience_id,
        token_id=principal.token_id,
    )
    await session.commit()
    return AttachmentOut.model_validate(attachment)


@router.get("/projects/{project_id}/attachments")
async def list_attachments(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
) -> list[AttachmentOut]:
    """The attachments of a project the caller can see, newest first."""
    rows = await service.list_visible(session, principal, access.project_id)
    return [AttachmentOut.model_validate(row) for row in rows]


@router.get("/attachments/{attachment_id}", responses=responses(404))
async def get_attachment(
    attachment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AttachmentOut:
    attachment, _ = await service.get_visible(session, principal, attachment_id)
    return AttachmentOut.model_validate(attachment)


@router.get(
    "/attachments/{attachment_id}/content",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}, **responses(404)},
)
async def download_attachment(
    attachment_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    wanted: Annotated[str | None, Header(alias="Range", include_in_schema=False)] = None,
) -> StreamingResponse:
    attachment, _ = await service.get_visible(session, principal, attachment_id)
    return await content_response(attachment, wanted)


@router.delete(
    "/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def trash_attachment(
    attachment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Move to the trash; purged after 30 days. A file imported into a page goes there only
    with its page: it is not found here."""
    from syna.pages.realtime import announce_stored
    from syna.whiteboards import service as whiteboards

    board_id = await whiteboards.lock_image_board(session, attachment_id)
    attachment, role = await service.get_visible(session, principal, attachment_id, lock=True)
    await service.trash(session, attachment, role)
    if board_id is not None and await whiteboards.repair_image_scene(
        session, board_id, principal.user_id
    ):
        await announce_stored(board_id, session)
    await session.commit()


@router.post("/attachments/{attachment_id}/restore", responses=responses(404))
async def restore_attachment(
    attachment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> AttachmentOut:
    """Take a file added to a page out of the trash, within the retention (editors)."""
    attachment, role = await service.get_visible(
        session, principal, attachment_id, lock=True, in_trash=True
    )
    await service.restore(session, attachment, role)
    await session.commit()
    return AttachmentOut.model_validate(attachment)
