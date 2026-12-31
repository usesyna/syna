"""Imports of the history of Slack: for the admins of a workspace, at a browser."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from syna import permissions
from syna.auth.before_body import SignedInFirst
from syna.auth.models import User
from syna.auth.principal import SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.imports.router import reject_oversized_body
from syna.permissions import Role
from syna.slack_import import service
from syna.slack_import.models import SlackImport, SlackImportState

router = APIRouter(tags=["slack import"], route_class=SignedInFirst)


class SlackPlace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    level_rank: int = Field(ge=0)


class SlackPersonOut(BaseModel):
    id: str = Field(description="The id of the person in Slack.")
    name: str
    email: str | None
    messages: int
    user_id: uuid.UUID | None = Field(
        description="The member their messages are attributed to. Null: they stay as a name."
    )


class SlackChannelOut(BaseModel):
    id: str = Field(description="The id of the channel in Slack.")
    kind: Literal["public", "private", "group", "direct"]
    name: str | None = Field(
        description="Null for a private conversation the caller was not in, as its dates are."
    )
    archived: bool
    messages: int
    replies: int
    files: int
    first_at: datetime | None
    last_at: datetime | None
    enters: list[str] = Field(
        description="Of a private one, who was in it and will read it, by their id in Slack: "
        "members whose account has the address Slack has for them, whoever they are matched to."
    )
    stays_out: list[str] = Field(description="Who was in it and will not read it.")
    place: SlackPlace | None = Field(description="Where it goes. Null: it is not imported.")
    existing: SlackPlace | None = Field(
        description="Where an earlier import put it, before this one starts: it goes on there "
        "or is left out."
    )
    readers: int | None = Field(description="How many people will read a public one, once chosen.")
    conversation_id: uuid.UUID | None = Field(
        description="The conversation it became, once it is all there, if the caller reads it."
    )
    skipped: Literal["changed", "nobody"] | None = Field(
        description="Why a chosen channel is left out: the conversation an earlier import made "
        "has other readers now, or nobody who was in it can enter."
    )


class SlackLeftOut(BaseModel):
    service: int = Field(description="Joins, renames and the other notices of Slack.")
    unreadable: int
    empty: int = Field(description="Messages with nothing Syna can show.")
    deleted: int
    repeated: int


class SlackSkippedFile(BaseModel):
    path: str
    reason: Literal["unsafe", "too_large", "unreadable", "same_folder"]


class SlackAnalysisOut(BaseModel):
    people: list[SlackPersonOut]
    channels: list[SlackChannelOut]
    left_out: SlackLeftOut
    skipped: list[SlackSkippedFile] = Field(description="Files of the archive left out.")
    skipped_count: int
    unknown_files: int


class SlackProgress(BaseModel):
    done: int
    total: int


class SlackReport(BaseModel):
    messages: int = 0
    files: int = 0
    files_missing: int = Field(default=0, description="Files of which only the name is kept.")


class SlackImportSummary(BaseModel):
    """What every admin of the workspace sees of an import."""

    id: uuid.UUID
    state: SlackImportState
    created_at: datetime
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    finished_at: datetime | None
    mine: bool = Field(description="Whether the caller uploaded it, and can open it.")
    can_remove: bool


class SlackImportOut(SlackImportSummary):
    workspace_id: uuid.UUID
    file_name: str
    size_bytes: int
    analysis: SlackAnalysisOut | None = Field(description="Null while the archive is read.")
    progress: SlackProgress | None
    report: SlackReport
    error: str | None = Field(description="Why it stopped, as a code.")
    can_resume: bool


class SlackChoices(BaseModel):
    model_config = ConfigDict(extra="forbid")

    people: dict[str, uuid.UUID | None] = Field(
        default={}, max_length=50_000, description="By id in Slack; null leaves a name."
    )
    channels: dict[str, SlackPlace | None] = Field(
        default={}, max_length=20_000, description="By id in Slack; null leaves it out."
    )


async def _import(
    import_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImport:
    return await service.get(session, principal, import_id)


async def _any_import(
    import_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImport:
    return await service.get(session, principal, import_id, own=False)


OwnImport = Annotated[SlackImport, Depends(_import)]


async def _summary(
    session: SessionDep, principal: SessionPrincipalDep, row: SlackImport
) -> SlackImportSummary:
    name = await session.scalar(select(User.name).where(User.id == row.created_by_id))
    return SlackImportSummary(
        id=row.id,
        state=row.state,
        created_at=row.created_at,
        created_by_id=row.created_by_id,
        created_by_name=name,
        finished_at=row.finished_at,
        mine=row.created_by_id == principal.user_id,
        can_remove=bool(row.targets)
        and row.state not in (SlackImportState.REMOVING, SlackImportState.REMOVED),
    )


async def _out(
    session: SessionDep, principal: SessionPrincipalDep, row: SlackImport
) -> SlackImportOut:
    analysis = None
    if row.analysis is not None:
        analysis = _analysis(
            row,
            await service.audiences(session, principal, row),
            await service.opened(session, principal, row),
        )
    summary = await _summary(session, principal, row)
    return SlackImportOut(
        **summary.model_dump(),
        workspace_id=row.workspace_id,
        file_name=row.file_name,
        size_bytes=row.size_bytes,
        analysis=analysis,
        progress=row.progress,
        report=SlackReport.model_validate(row.report),
        error=row.error,
        can_resume=row.state is SlackImportState.FAILED
        and row.archive_id is not None
        and row.analysis is not None,
    )


def _analysis(
    row: SlackImport, audiences: dict[str, service.Audience], opened: dict[str, uuid.UUID]
) -> SlackAnalysisOut:
    people, places = row.choices["people"], row.choices["channels"]
    channels = []
    for channel in row.analysis["channels"]:
        key, target = channel["id"], row.targets.get(channel["id"], {})
        audience = audiences[key]
        shown = {name: value for name, value in channel.items() if name != "members"}
        if not audience.named:
            shown |= {"name": None, "first_at": None, "last_at": None, "archived": False}
        channels.append(
            SlackChannelOut(
                **shown,
                enters=audience.enters,
                stays_out=audience.stays_out,
                place=places.get(key),
                existing=audience.existing,
                readers=audience.readers,
                conversation_id=opened.get(key),
                skipped=target.get("skipped") or ("changed" if audience.moved else None),
            )
        )
    return SlackAnalysisOut(
        people=[
            SlackPersonOut(**person, user_id=people.get(person["id"]))
            for person in row.analysis["people"]
        ],
        channels=channels,
        left_out=SlackLeftOut(
            **{
                reason: row.analysis["left_out"].get(reason, 0)
                for reason in SlackLeftOut.model_fields
            }
        ),
        skipped=row.analysis["skipped"],
        skipped_count=row.analysis["skipped_count"],
        unknown_files=row.analysis["unknown_files"],
    )


AsAdmin = Annotated[
    permissions.WorkspaceAccess, Depends(permissions.require_workspace_role(Role.ADMIN))
]


@router.post(
    "/workspaces/{workspace_id}/slack-imports",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 413, 422),
    dependencies=[Depends(reject_oversized_body)],
)
async def create_slack_import(
    file: UploadFile, access: AsAdmin, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImportOut:
    """Upload an export of Slack. A job reads it (`analyzing`, then `analyzed`): nothing is
    written until it is confirmed."""
    row = await service.create(session, access, file)
    await session.commit()
    return await _out(session, principal, row)


@router.get("/workspaces/{workspace_id}/slack-imports", responses=responses(403, 404))
async def list_slack_imports(
    access: AsAdmin, principal: SessionPrincipalDep, session: SessionDep
) -> list[SlackImportSummary]:
    """The imports of the workspace, newest first. What is in one is only for who uploaded
    it: it says who was in private conversations."""
    return [
        await _summary(session, principal, row)
        for row in await service.list_imports(session, access.workspace_id)
    ]


@router.get("/slack-imports/{import_id}", responses=responses(404))
async def get_slack_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImportOut:
    """What is in the archive, the choices, the progress and what came in."""
    return await _out(session, principal, row)


@router.patch("/slack-imports/{import_id}", responses=responses(403, 404, 409, 422))
async def update_slack_import(
    payload: SlackChoices, row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImportOut:
    """Match people to members and choose the channels; what is not named stays as it is."""
    await service.change(
        session,
        principal,
        row,
        people=payload.people,
        channels={
            key: place.model_dump(mode="json") if place else None
            for key, place in payload.channels.items()
        },
    )
    await session.commit()
    return await _out(session, principal, row)


@router.post("/slack-imports/{import_id}/confirm", responses=responses(403, 404, 409, 422))
async def confirm_slack_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImportOut:
    """Bring in what was chosen, in the background. One that failed goes on from there."""
    await service.confirm(session, principal, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/slack-imports/{import_id}/cancel", responses=responses(404, 409))
async def cancel_slack_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> SlackImportOut:
    """Drop an import that brought nothing in, with its archive."""
    await service.cancel(session, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/slack-imports/{import_id}/remove", responses=responses(404, 409))
async def remove_slack_import(
    row: Annotated[SlackImport, Depends(_any_import)],
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SlackImportSummary:
    """Delete for good everything the import brought in, in the background. Any admin may."""
    await service.remove(session, row)
    await session.commit()
    return await _summary(session, principal, row)
