"""Imports of Notion exports and Obsidian vaults: upload and analyze, confirm, follow, undo."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from syna.auth.before_body import SignedInFirst
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.imports import service
from syna.imports.models import Import, ImportState
from syna.imports.plan import ImportFormat
from syna.pages.realtime import rooms
from syna.permissions import ProjectAccess, Role, require_project_role
from syna.storage import service as storage

router = APIRouter(tags=["imports"], route_class=SignedInFirst)

_MULTIPART_OVERHEAD = 64 * 1024


class ImportIssue(BaseModel):
    path: str = Field(description="Path of the element inside the archive.")
    reason: str = Field(description="What happened to it, in plain language.")


class ImportAnalysis(BaseModel):
    pages: int = Field(description="Pages that will be created, the root page included.")
    databases: int = Field(description="Notion databases, imported as pages holding a table.")
    attachments: int = Field(description="Images and files that will be stored.")
    attachment_bytes: int
    skipped: list[ImportIssue] = Field(description="What will not be imported, and why.")
    degraded: list[ImportIssue] = Field(
        description="What will be imported with a loss (a link kept as text, an embed shown "
        "as a link)."
    )


class ImportDuplicate(BaseModel):
    import_id: uuid.UUID
    state: ImportState
    created_at: datetime


class ImportTarget(BaseModel):
    parent_page_id: uuid.UUID | None = Field(description="Null: at the root of the project.")
    level_rank: int
    audience: int = Field(description="How many people will be able to read the imported pages.")


class ImportProgress(BaseModel):
    step: str = Field(description="queued, reading, pages, attachments or content.")
    done: int
    total: int


class ImportCreatedPage(BaseModel):
    page_id: uuid.UUID
    title: str
    parent_id: uuid.UUID | None


class ImportReport(ImportAnalysis):
    root_page_id: uuid.UUID
    created: list[ImportCreatedPage]


class ImportOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    format: ImportFormat
    file_name: str
    size_bytes: int
    state: ImportState = Field(
        description="analyzed (waiting for confirmation), queued, running, done, failed, "
        "undone or cancelled."
    )
    created_at: datetime
    target: ImportTarget
    analysis: ImportAnalysis | None = Field(
        description="Null when details_hidden: the caller cannot read everything it created."
    )
    duplicates: list[ImportDuplicate] = Field(
        description="Earlier imports of the same archive into this project: importing again "
        "creates the pages a second time."
    )
    progress: ImportProgress | None
    report: ImportReport | None = Field(description="Set once done, unless details_hidden.")
    root_page_id: uuid.UUID | None = Field(description="Set once done, unless details_hidden.")
    details_hidden: bool = Field(
        description="True when some page the import created is out of the caller's reach: "
        "the analysis, the report and the root page are then left out."
    )
    error: str | None = Field(description="Why the import failed, in plain language.")
    finished_at: datetime | None
    undo_until: datetime | None = Field(description="Set while the import can be undone.")


class ImportTargetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_page_id: uuid.UUID | None = None
    level_rank: int | None = Field(default=None, ge=0)


async def _out(session: SessionDep, principal: PrincipalDep, row: Import) -> ImportOut:
    duplicates = await service.duplicates(session, principal, row)
    shown, report = await service.visible_report(session, principal, row)
    return ImportOut(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        format=row.format,
        file_name=row.file_name,
        size_bytes=row.size_bytes,
        state=row.state,
        created_at=row.created_at,
        target=ImportTarget(
            parent_page_id=row.parent_page_id,
            level_rank=row.level_rank,
            audience=await service.audience(session, row),
        ),
        analysis=ImportAnalysis.model_validate(row.analysis) if shown else None,
        duplicates=[
            ImportDuplicate(import_id=other.id, state=other.state, created_at=other.created_at)
            for other in duplicates
        ],
        progress=ImportProgress.model_validate(row.progress) if row.progress else None,
        report=ImportReport.model_validate(report) if report else None,
        root_page_id=row.root_page_id if shown else None,
        details_hidden=not shown,
        error=row.error,
        finished_at=row.finished_at,
        undo_until=service.undo_until(row),
    )


def reject_oversized_body(request: Request) -> None:
    length = request.headers.get("content-length")
    limit = service.archive_limit_bytes()
    if (
        length
        and length.isascii()
        and length.isdigit()
        and int(length) > limit + _MULTIPART_OVERHEAD
    ):
        raise storage.too_large_error(limit)


async def _import(import_id: uuid.UUID, principal: PrincipalDep, session: SessionDep) -> Import:
    return await service.get_import(session, principal, import_id)


ImportDep = Annotated[Import, Depends(_import)]


@router.post(
    "/projects/{project_id}/imports",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(reject_oversized_body)],
    responses=responses(404, 409, 413, 422),
)
async def create_import(
    file: UploadFile,
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
    format: Annotated[
        ImportFormat | None, Form(description="Recognized from the archive when left out.")
    ] = None,
    parent_page_id: Annotated[
        uuid.UUID | None, Form(description="A doc page of the project; the root when left out.")
    ] = None,
    level_rank: Annotated[
        int | None, Form(ge=0, description="Defaults to the parent's level, or the project's.")
    ] = None,
) -> ImportOut:
    """Upload a Notion export or a zipped Obsidian vault and analyze it. Nothing is created yet.

    The answer is the dry run: how many pages and attachments, what will be
    skipped or degraded, who will be able to read the result, and earlier
    imports of the same archive. Confirm to run it.
    """
    row = await service.create_import(
        session,
        principal,
        access.project_id,
        file,
        plan_format=format,
        parent_page_id=parent_page_id,
        level_rank=level_rank,
    )
    await session.commit()
    return await _out(session, principal, row)


@router.get("/projects/{project_id}/imports")
async def list_imports(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
) -> list[ImportOut]:
    """The caller's imports into the project, newest first."""
    return [
        await _out(session, principal, row)
        for row in await service.list_imports(session, principal, access)
    ]


@router.get("/imports/{import_id}", responses=responses(404))
async def get_import(row: ImportDep, principal: PrincipalDep, session: SessionDep) -> ImportOut:
    """The analysis, the progress while it runs, and the report once done."""
    return await _out(session, principal, row)


@router.patch("/imports/{import_id}", responses=responses(404, 409))
async def update_import_target(
    payload: ImportTargetUpdate, row: ImportDep, principal: PrincipalDep, session: SessionDep
) -> ImportOut:
    """Choose another parent page or level before confirming; the audience is computed again."""
    changes: dict[str, Any] = payload.model_dump(exclude_unset=True)
    await service.change_target(session, principal, row, changes)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/imports/{import_id}/confirm", responses=responses(404, 409))
async def confirm_import(row: ImportDep, principal: PrincipalDep, session: SessionDep) -> ImportOut:
    """Run the import in the background. A failed import can be confirmed again."""
    await service.confirm(session, principal, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/imports/{import_id}/cancel", responses=responses(404, 409))
async def cancel_import(row: ImportDep, principal: PrincipalDep, session: SessionDep) -> ImportOut:
    """Drop an import that was not run, with its uploaded archive."""
    await service.cancel(session, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/imports/{import_id}/undo", responses=responses(404, 409))
async def undo_import(row: ImportDep, principal: PrincipalDep, session: SessionDep) -> ImportOut:
    """Move everything the import created to the trash (restorable from there for 30 days).

    Possible for 7 days after the import finished. Pages created under the
    imported pages since then go with them.
    """
    trashed = await service.undo(session, principal, row)
    await session.commit()
    rooms.recheck(trashed)
    return await _out(session, principal, row)
