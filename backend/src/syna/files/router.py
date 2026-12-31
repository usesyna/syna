"""Files in memory: upload into a project, list, read the extraction state, retry."""

import uuid
from typing import Annotated, Self

from fastapi import APIRouter, Body, Depends, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from syna import permissions
from syna.auth.before_body import SignedInFirst
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.files import library, service
from syna.files.library import FileFilters, FileLens, FileSort, FileState, SortOrder
from syna.files.schemas import (
    FileBatchPage,
    FileDetailOut,
    FileExtraction,
    FileIds,
    FileInsert,
    FileInsertOut,
    FileOrigin,
    FilesSummary,
    ProjectFilePage,
    TypeGroup,
)
from syna.memory.schemas import MemoryItemOut
from syna.permissions import ProjectAccess, Role, require_project_role
from syna.storage import service as storage

router = APIRouter(tags=["files"], route_class=SignedInFirst)

# Room for the multipart envelope around the files.
_MULTIPART_OVERHEAD = 256 * 1024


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
            item=MemoryItemOut.of(stored.item, author_name=stored.item.author_name),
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
                scanned_pages=file.scanned_pages,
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
    extracted from PDF, Word, Markdown, plain text, HTML and CSV, and read from scans and
    photos of documents.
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


def _filters(
    q: Annotated[str | None, Query(max_length=255, description="Part of the name.")] = None,
    lens: FileLens | None = None,
    types: Annotated[list[TypeGroup] | None, Query(alias="type")] = None,
    origins: Annotated[
        list[FileOrigin] | None,
        Query(alias="origin", description="upload (in memory), page (added to a page), import."),
    ] = None,
    uploader: Annotated[
        str | None,
        Query(pattern=r"^[ut]:[0-9a-fA-F-]{36}$", description="The `key` of an uploader."),
    ] = None,
    agent: Annotated[
        bool | None, Query(description="Only files uploaded by agents, or only by people.")
    ] = None,
    batch_id: uuid.UUID | None = None,
) -> FileFilters:
    return FileFilters(
        query=q,
        lens=lens,
        types=types or (),
        origins=origins or (),
        uploader=uploader.lower() if uploader else None,
        agent=agent,
        batch_id=batch_id,
    )


Filters = Annotated[FileFilters, Depends(_filters)]


def _state(access: ProjectAccess, state: FileState) -> FileState:
    if state is FileState.TRASH:
        permissions.ensure_role(access, Role.EDITOR)
    return state


@router.get("/projects/{project_id}/files")
async def list_project_files(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    filters: Filters,
    state: Annotated[
        FileState, Query(description="trash: the files in the trash (editors).")
    ] = FileState.LIVE,
    sort: FileSort = FileSort.DATE,
    order: SortOrder = SortOrder.DESC,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ProjectFilePage:
    """The files of the project the caller can read: in memory, added to pages or imported.

    Nothing the caller cannot read is counted: twins (files with the same content),
    copies and the pages a file is used in are computed over what they can read.
    ``lens``: ``used`` in a page, ``unused`` (and not a copy), ``copies`` (unused
    duplicates of a kept file), ``duplicates`` (all files that have a twin), ``old``
    (over six months and unused), ``large`` (over 10 MiB). Pass ``next_cursor`` back
    as ``cursor`` with the same sort for the next page.
    """
    return await library.list_files(
        session,
        principal,
        access.project_id,
        state=_state(access, state),
        filters=filters,
        sort=sort,
        order=order,
        cursor=cursor,
        limit=limit,
    )


@router.get("/projects/{project_id}/files/batches")
async def list_project_file_batches(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    filters: Filters,
    state: Annotated[
        FileState, Query(description="trash: the files in the trash (editors).")
    ] = FileState.LIVE,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> FileBatchPage:
    """The files of the project grouped by upload batch, newest first, with the same filters.

    A batch lists its first 24 files. ``duplicate_of`` names an earlier batch when every
    file of this one is an unused copy of a file of that batch.
    """
    return await library.list_batches(
        session,
        principal,
        access.project_id,
        state=_state(access, state),
        filters=filters,
        cursor=cursor,
        limit=limit,
    )


@router.get("/projects/{project_id}/files/summary")
async def summarize_project_files(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    origins: Annotated[list[FileOrigin] | None, Query(alias="origin")] = None,
    state: Annotated[
        FileState, Query(description="trash: the files in the trash (editors).")
    ] = FileState.LIVE,
) -> FilesSummary:
    """How many files the caller can read, how they are used, and the facets of the filters.

    ``used``, ``unused`` and ``copies`` add up to the total. The ``origins`` facet counts
    every origin whatever ``origin`` chooses.
    """
    return await library.summarize(
        session, principal, access.project_id, state=_state(access, state), origins=origins or ()
    )


@router.post("/projects/{project_id}/files/trash", responses=responses(403, 404))
async def trash_project_files(
    payload: FileIds,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
) -> FileIds:
    """Move files to the trash, all or none (editors): files in memory go with their item.

    They can be restored until they are purged after the retention of the trash. A file
    imported into a page (``trash_with_page``) goes there only with its page: it is not found.
    """
    ids = await library.trash_files(session, principal, access.project_id, payload.ids)
    await session.commit()
    return FileIds(ids=ids)


@router.post("/projects/{project_id}/files/restore", responses=responses(403, 404))
async def restore_project_files(
    payload: FileIds,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
) -> FileIds:
    """Take files out of the trash, all or none (editors); not a file imported into a page."""
    ids = await library.restore_files(session, principal, access.project_id, payload.ids)
    await session.commit()
    return FileIds(ids=ids)


@router.get("/projects/{project_id}/files/{file_id}", responses=responses(404))
async def get_project_file(
    file_id: uuid.UUID,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    state: Annotated[
        FileState, Query(description="trash: a file in the trash (editors).")
    ] = FileState.LIVE,
) -> FileDetailOut:
    """A file of the project, by its id (the memory item, or the attachment of a file of a
    page), with the pages the caller can open that show it (at most 50)."""
    return await library.get_file(
        session, principal, access.project_id, file_id, state=_state(access, state)
    )


@router.put(
    "/projects/{project_id}/files/{file_id}/level",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 422),
)
async def raise_project_file_level(
    file_id: uuid.UUID,
    level_rank: Annotated[int, Body(embed=True, ge=0)],
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
) -> None:
    """Raise a file's level within the editor's clearance."""
    await library.raise_file_level(session, principal, access.project_id, file_id, level_rank)
    await session.commit()


@router.post("/projects/{project_id}/files/{file_id}/insert", responses=responses(404, 409, 413))
async def insert_project_file(
    file_id: uuid.UUID,
    payload: FileInsert,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
) -> FileInsertOut:
    """Add a block showing the file at the end of a doc page of the project (its editors).

    Written like any edit of the page: people who have it open see the block at once.
    """
    return await library.insert_into_page(
        session, principal, access.project_id, file_id, payload.page_id
    )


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
