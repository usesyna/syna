"""Workspace exports: request, follow, download."""

import uuid
from datetime import datetime
from typing import Self

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from syna.auth.principal import SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.exports import service
from syna.exports.models import Export, ExportStatus
from syna.permissions import require_workspace_access

router = APIRouter(tags=["exports"])


class ExportCreate(BaseModel):
    project_id: uuid.UUID | None = Field(
        default=None, description="Export only this project (project admins can do this)."
    )


class ExportError(BaseModel):
    code: str = Field(description="no_access, too_large or failed.")
    message: str = Field(description="What happened and what to do, in plain language.")


class ExportOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    status: ExportStatus
    stage: str | None = Field(description="While running: pages, memory, attachments, packing.")
    progress: int = Field(description="Percent done.")
    counts: dict[str, int] = Field(
        description="pages, databases, memory_items, facts, whiteboards, attachments."
    )
    size_bytes: int | None
    error: ExportError | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime | None = Field(description="Until when the file can be downloaded.")
    download_path: str | None = Field(
        description="Relative to the API root, with your browser session, while ready."
    )

    @classmethod
    def of(cls, export: Export, *, downloadable: bool = True) -> Self:
        ready = export.status is ExportStatus.READY and downloadable
        show_counts = ready or export.status not in (ExportStatus.READY, ExportStatus.EXPIRED)
        return cls(
            id=export.id,
            workspace_id=export.workspace_id,
            project_id=export.project_id,
            status=export.status,
            stage=export.stage,
            progress=export.progress,
            counts=export.counts if show_counts else {},
            size_bytes=export.size_bytes if ready else None,
            error=ExportError(code=export.error_code, message=export.error_message or "")
            if export.error_code
            else None,
            created_at=export.created_at,
            started_at=export.started_at,
            finished_at=export.finished_at,
            expires_at=export.expires_at,
            download_path=f"/exports/{export.id}/download" if ready else None,
        )


@router.post(
    "/workspaces/{workspace_id}/exports",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409),
)
async def request_export(
    workspace_id: uuid.UUID,
    payload: ExportCreate,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> ExportOut:
    """Prepare an export of the workspace (owners and admins) or of one project (its admins).

    It contains what you can read at your clearance when it is built: say so in
    the interface, whatever the workspace holds. At most two exports are prepared
    for a person at a time (409 `export.too_many`), one per workspace or project
    (409 `export.in_progress`). Exports ready to download or being prepared are
    limited per person (409 `export.too_many_ready`) and per workspace (409
    `export.workspace_too_many_ready`), `params.limit` saying how many. Follow it with
    `GET /exports/{id}`; the file is kept for `SYNA_EXPORT_RETENTION_HOURS`.
    """
    export = await service.request_export(session, principal, workspace_id, payload.project_id)
    await session.commit()
    return ExportOut.of(export)


@router.get("/workspaces/{workspace_id}/exports", responses=responses(404))
async def list_exports(
    workspace_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> list[ExportOut]:
    """Your exports of this workspace, newest first.

    `download_path` is null for an export that holds something you no longer
    reach (a lower clearance, a private channel you left): it cannot be
    downloaded, and `GET /exports/{id}` answers 404 for it.
    """
    await require_workspace_access(session, principal, workspace_id)
    return [
        ExportOut.of(export, downloadable=downloadable)
        for export, downloadable in await service.list_exports(session, principal, workspace_id)
    ]


@router.get("/exports/{export_id}", responses=responses(404))
async def get_export(
    export_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> ExportOut:
    """One of your exports, while you may still export its workspace or project and,
    once ready, still reach everything in it; otherwise 404 `export.not_found`."""
    return ExportOut.of(await service.get_own(session, principal, export_id))


@router.get(
    "/exports/{export_id}/download",
    responses={
        **responses(404, 409),
        200: {
            "content": {"application/zip": {}},
            "description": "The zip of the export.",
            "headers": {"Content-Length": {"schema": {"type": "integer"}}},
        },
    },
    response_class=StreamingResponse,
)
async def download_export(
    export_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> StreamingResponse:
    """Download a ready export: only the person who requested it, with a browser session,
    while they may still export and still reach everything in it (404 otherwise)."""
    export = await service.get_own(session, principal, export_id)
    stream = await service.open_download(session, principal, export)
    name = await service.file_name(session, export)
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if export.size_bytes is not None:
        headers["Content-Length"] = str(export.size_bytes)
    await session.commit()
    return StreamingResponse(
        service.checked_chunks(principal, export_id, stream),
        media_type="application/zip",
        headers=headers,
    )
