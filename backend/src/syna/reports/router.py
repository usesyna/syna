"""Reporting, and dealing with what was reported."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, StringConstraints

from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.reports import service
from syna.reports.models import ContentReportReason, ReportedKind
from syna.workspaces import people

router = APIRouter(tags=["reports"])

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=service.NOTE_MAX)]


class ReportOptions(BaseModel):
    """What the caller is told before they report something."""

    reaches_someone: bool = Field(
        description="Whether anyone else who manages the workspace can receive it."
    )
    needs_copy: bool = Field(
        description="Who receives it does not read that conversation: a copy of the message is "
        "sent with it."
    )
    already_reported: bool = Field(description="The caller has a report of it still open.")


class ContentReportIn(BaseModel):
    kind: ReportedKind
    target_id: uuid.UUID
    workspace_id: uuid.UUID | None = Field(
        default=None, description="Of a person: where the caller meets them."
    )
    reason: ContentReportReason
    note: Note | None = None
    send_copy: bool = Field(
        default=False, description="The caller knows that a copy of the message is sent."
    )


class ReportCopy(BaseModel):
    text: str
    written_at: datetime
    files: int = Field(description="How many files stayed with the message.")


class ReportPerson(BaseModel):
    user_id: uuid.UUID
    name: str


class ContentReportOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: ReportedKind
    target_id: uuid.UUID
    reason: ContentReportReason
    note: str | None
    created_at: datetime
    reporter: ReportPerson | None
    reported: ReportPerson | None = Field(
        description="Who wrote it. Null for an answer of the assistant or an integration."
    )
    place: str | None = Field(description="The channel, or the page.")
    path: str | None = Field(
        description="Where it opens. Null for a conversation the caller does not read."
    )
    copied: ReportCopy | None = Field(
        description="Of a direct or group conversation: the message, sent by who reports it."
    )
    is_gone: bool = Field(description="It was deleted, or moved to the trash.")
    can_remove: bool = Field(description="Whether the caller may delete it.")


@router.get("/reports/options", responses=responses(404))
async def get_report_options(
    kind: ReportedKind,
    target_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    workspace_id: Annotated[uuid.UUID | None, Query(description="Of a person.")] = None,
) -> ReportOptions:
    """What happens if the caller reports this: whether it reaches anyone, and with a copy."""
    thing = await service.find(session, principal, kind, target_id, workspace_id)
    return ReportOptions(
        reaches_someone=bool(await service.receivers(session, thing, principal.user_id)),
        needs_copy=thing.is_private,
        already_reported=await service.open_report(session, principal.user_id, thing) is not None,
    )


@router.post(
    "/reports",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409, 422, 429),
)
async def report_something(
    payload: ContentReportIn, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Report a message, a comment, a page or a person to who manages the workspace. The person
    who is reported is never told."""
    wait = service.hourly.hit(str(principal.user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "report.too_many",
            "You reported many things in the last hour: try again later",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    thing = await service.find(
        session, principal, payload.kind, payload.target_id, payload.workspace_id
    )
    await service.report(
        session,
        principal,
        thing,
        reason=payload.reason,
        note=payload.note or None,
        send_copy=payload.send_copy,
    )
    await session.commit()


@router.get("/reports/{report_id}", responses=responses(404))
async def get_report(
    report_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> ContentReportOut:
    """An open report, for who received it."""
    found = await service.received(session, principal, report_id)
    made = found.report
    names = await people.names(session, principal, [made.reporter_id, made.reported_id])

    def person(user_id: uuid.UUID | None) -> ReportPerson | None:
        return ReportPerson(user_id=user_id, name=names[user_id]) if user_id in names else None

    return ContentReportOut(
        id=made.id,
        workspace_id=made.workspace_id,
        kind=made.kind,
        target_id=made.target_id,
        reason=made.reason,
        note=made.note,
        created_at=made.created_at,
        reporter=person(made.reporter_id),
        reported=person(made.reported_id),
        place=found.place,
        path=found.path,
        copied=ReportCopy(**made.copy) if made.copy else None,
        is_gone=found.is_gone,
        can_remove=found.can_remove,
    )


@router.post(
    "/reports/{report_id}/close",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def close_report(
    report_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Say it is dealt with, for everyone who received it."""
    await service.close(session, principal, report_id)
    await session.commit()


allow_guests(get_report_options, report_something)
