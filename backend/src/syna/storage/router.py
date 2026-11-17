"""Attachments: upload into a project, list, read, download and trash."""

import uuid
from datetime import datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import ProjectAccess, Role, require_project_role
from syna.storage import service
from syna.storage.backend import BlobNotFound, get_storage

router = APIRouter(tags=["attachments"])

# Shown in the browser rather than downloaded; anything else is an attachment.
INLINE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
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
        and length.isdigit()
        and int(length) > service.upload_limit_bytes() + (_MULTIPART_OVERHEAD)
    ):
        raise service.too_large_error()


def _content_disposition(file_name: str, inline: bool) -> str:
    fallback = file_name.encode("ascii", "ignore").decode().replace('"', "") or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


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
    level_rank: Annotated[
        int | None, Form(ge=0, description="Defaults to the project's default level.")
    ] = None,
) -> AttachmentOut:
    """Upload a file into a project, at a level within the caller's clearance."""
    attachment = await service.create_attachment(
        session,
        access,
        file,
        file_name=file.filename,
        content_type=file.content_type,
        level_rank=level_rank,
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
    attachment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> StreamingResponse:
    attachment, _ = await service.get_visible(session, principal, attachment_id)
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
        media_type=attachment.content_type if inline else service.DEFAULT_CONTENT_TYPE,
        headers={
            "Content-Length": str(attachment.size_bytes),
            "Content-Disposition": _content_disposition(attachment.file_name, inline),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete(
    "/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def trash_attachment(
    attachment_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Move to the trash; purged after 30 days."""
    attachment, role = await service.get_visible(session, principal, attachment_id, lock=True)
    await service.trash(session, attachment, role)
    await session.commit()
