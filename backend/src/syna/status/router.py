"""Instance status and the retry of failed jobs."""

import logging
from typing import Annotated, Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna import status as status_sections
from syna.config import ROOT_DIR
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.jobs import overview
from syna.jobs.overview import FailedJob, QueueDepth, WorkerHeartbeat
from syna.permissions import Principal, require_instance_admin
from syna.storage import service as storage
from syna.storage.service import StorageUsage

router = APIRouter(prefix="/instance/status", tags=["instance"])

InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]

ALEMBIC_INI = ROOT_DIR / "backend" / "alembic.ini"

logger = logging.getLogger("syna.status")


class WorkerStatus(BaseModel):
    running: bool = Field(description="At least one worker sent a heartbeat recently.")
    workers: list[WorkerHeartbeat]


class MigrationStatus(BaseModel):
    current: list[str] = Field(description="Revisions applied to the database.")
    expected: list[str] | None = Field(description="Head revisions of this version of Syna.")
    up_to_date: bool | None


class InstanceStatus(BaseModel):
    worker: WorkerStatus
    queue: list[QueueDepth]
    failed_jobs: list[FailedJob] = Field(description="The 50 most recent.")
    migrations: MigrationStatus
    storage: StorageUsage
    sections: dict[str, Any] = Field(description="Sections added by other parts of Syna.")


async def _migrations(session: AsyncSession) -> MigrationStatus:
    current = sorted(await session.scalars(text("SELECT version_num FROM alembic_version")))
    expected = None
    if ALEMBIC_INI.exists():
        expected = sorted(ScriptDirectory.from_config(Config(ALEMBIC_INI)).get_heads())
    return MigrationStatus(
        current=current,
        expected=expected,
        up_to_date=current == expected if expected is not None else None,
    )


async def _sections(session: AsyncSession) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for name, section in status_sections.sections().items():
        try:
            results[name] = await section(session)
        except Exception:
            logger.exception("Status section %s failed", name)
            await session.rollback()
            results[name] = {"error": "This section could not be computed; see the API log"}
    return results


@router.get("")
async def get_instance_status(_: InstanceAdmin, session: SessionDep) -> InstanceStatus:
    workers = await overview.workers(session)
    return InstanceStatus(
        worker=WorkerStatus(running=bool(workers), workers=workers),
        queue=await overview.queue_depth(session),
        failed_jobs=await overview.failed_jobs(session),
        migrations=await _migrations(session),
        storage=await storage.usage(session),
        sections=await _sections(session),
    )


@router.post(
    "/jobs/{job_id}/retry",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def retry_failed_job(job_id: int, _: InstanceAdmin, session: SessionDep) -> None:
    """Put a failed job back in the queue. When the same work waits there already (409
    ``job.already_queued``), the failed entry is only removed. When a job for the same thing
    waits to do something else (409 ``job.blocked``), the entry stays for later."""
    waits = False
    try:
        if not await overview.retry_failed_job(session, job_id):
            raise ApiError(status.HTTP_404_NOT_FOUND, "job.not_found", "No failed job has this id")
    except overview.AlreadyQueued:
        waits = True
    except overview.Blocked as exc:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "job.blocked",
            "Another job for the same thing is waiting: try again once it has run",
        ) from exc
    await events.emit(session, "job.retry", target_type="job", target_id=str(job_id))
    await session.commit()
    if waits:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "job.already_queued",
            "This work is already waiting in the queue: the failed entry was removed",
        )
