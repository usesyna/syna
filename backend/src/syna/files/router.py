"""Files in memory: upload into a project, list, read the extraction state, retry."""

import uuid
from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.files import service
from syna.files.extract import ExtractionState
from syna.memory.schemas import MemoryItemOut
from syna.permissions import ProjectAccess, Role, require_project_role
from syna.storage import service as storage

router = APIRouter(tags=["files"])

# Room for the multipart envelope around the files.
_MULTIPART_OVERHEAD = 256 * 1024


class FileExtraction(BaseModel):
    state: ExtractionState = Field(
        description="queued, done, no_text (a scan or an empty file), unsupported, "
        "too_large or failed."
    )
    detail: str | None = Field(description="Why there is no text, in plain language.")
    requested_at: datetime
    finished_at: datetime | None
    page_count: int | None
    truncated: bool = Field(description="The text was cut at the character limit.")


class MemoryFileOut(BaseModel):
    item: MemoryItemOut
    attachment_id: uuid.UUID | None = Field(
        description="Download at /attachments/{id}/content; null when the original is gone."
    )
    file_name: str | None
    content_type: str | None = Field(description="Recognized from the content.")
    size_bytes: int | None
    file_type: str = Field(
        description="pdf, docx, markdown, html, csv, text, image, archive or other."
    )
    extraction: FileExtraction

    @classmethod
    def of(cls, stored: service.StoredFile) -> Self:
        file, attachment = stored.file, stored.attachment
        return cls(
            item=MemoryItemOut.of(stored.item),
            attachment_id=attachment.id if attachment else None,
            file_name=attachment.file_name if attachment else stored.item.title,
            content_type=attachment.content_type if attachment else None,
            size_bytes=attachment.size_bytes if attachment else None,
            file_type=file.file_type,
            extraction=FileExtraction(
                state=file.extraction_state,
                detail=file.extraction_detail,
                requested_at=file.extraction_requested_at,
                finished_at=file.extracted_at,
                page_count=file.page_count,
                truncated=file.truncated,
            ),
        )


def _reject_oversized_body(request: Request) -> None:
    """Refuse early when the announced body cannot fit the files allowed in one upload."""
    length = request.headers.get("content-length")
    limit = service.MAX_FILES_PER_UPLOAD * storage.upload_limit_bytes() + _MULTIPART_OVERHEAD
    if length and length.isascii() and length.isdigit() and int(length) > limit:
        raise storage.too_large_error()


@router.post(
    "/projects/{project_id}/files",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_reject_oversized_body)],
)
async def upload_memory_files(
    files: list[UploadFile],
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
    level_rank: Annotated[
        int | None, Form(ge=0, description="Defaults to the project's default level.")
    ] = None,
    upload_batch_id: Annotated[
        uuid.UUID | None,
        Form(
            description="Groups uploads sent in several requests: the same new id with each. "
            "Without it, files join the caller's batch of the last 90 seconds."
        ),
    ] = None,
) -> list[MemoryFileOut]:
    """Upload files into the memory of a project; their text is extracted in the background.

    Every file becomes a memory item at the chosen level (within the caller's
    clearance). Files of any type are stored and findable by name; text is
    extracted from PDF, Word, Markdown, plain text, HTML and CSV.
    """
    stored = await service.upload_files(
        session,
        principal,
        access.project_id,
        files,
        level_rank=level_rank,
        upload_batch_id=upload_batch_id,
    )
    await session.commit()
    return [MemoryFileOut.of(entry) for entry in stored]


@router.get("/projects/{project_id}/files")
async def list_memory_files(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[MemoryFileOut]:
    """Files of the project the caller can read, newest first."""
    stored = await service.list_files(session, principal, access.project_id, limit=limit)
    return [MemoryFileOut.of(entry) for entry in stored]


@router.get("/memory/items/{item_id}/file")
async def get_memory_file(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MemoryFileOut:
    """The file behind a memory item and the state of its text extraction."""
    return MemoryFileOut.of(await service.get_file(session, principal, item_id))


@router.post("/memory/items/{item_id}/file/extraction")
async def retry_memory_file_extraction(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MemoryFileOut:
    """Extract the text again (editors), for example after a failure or a change of limits."""
    stored = await service.retry_extraction(session, principal, item_id)
    await session.commit()
    return MemoryFileOut.of(stored)
