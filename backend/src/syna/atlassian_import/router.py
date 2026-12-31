"""Imports of Confluence and Jira: for the admins of a workspace, at a browser."""

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from syna import language, permissions
from syna.atlassian_import import screens, service
from syna.atlassian_import.models import (
    AtlassianImport,
    AtlassianImportState,
    OutcomeState,
    Product,
)
from syna.atlassian_import.report_words import code_text
from syna.auth.before_body import SignedInFirst
from syna.auth.models import User
from syna.auth.principal import SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.permissions import Role
from syna.storage import service as storage
from syna.storage.download import content_response
from syna.storage.models import Attachment

router = APIRouter(tags=["atlassian import"], route_class=SignedInFirst)

_MULTIPART_OVERHEAD = 64 * 1024

_TIMEZONE = (
    "The time zone of the old server, such as `Europe/Rome`: the dates of a backup have none, "
    "and not every backup says it."
)
_NESTED = (
    "Whether who is in a group inside another counted as in the outer one there. Null: as the "
    "backup says, and no when it does not."
)


# --- What goes out ----------------------------------------------------------


class AtlassianBackupFile(BaseModel):
    name: str
    size_bytes: int
    modified_at: datetime


class AtlassianStart(BaseModel):
    max_mb: int = Field(description="How large an upload may be.")
    folder: str | None = Field(
        description="Where the operator of the server leaves the backups of this workspace. "
        "Null when they named no folder."
    )
    backups: list[AtlassianBackupFile] = Field(description="The files in it now.")
    folders: list[str] = Field(
        description="The folders in it: a backup that was unpacked, or its attachments."
    )


class AtlassianReading(BaseModel):
    """What only the admin knows of how to read a backup."""

    model_config = ConfigDict(extra="forbid")

    timezone: str | None = Field(default=None, max_length=64, description=_TIMEZONE)
    nested_groups: bool | None = Field(default=None, description=_NESTED)


class AtlassianPlaceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    level_rank: int = Field(ge=0)
    open: bool | None = Field(
        default=None,
        description="Open it to everybody in the workspace, also who had no account in the "
        "source. Only for one that `everyone` read there, which otherwise is for those who had "
        "an account there and have one here, and for one the backup does not tell who read "
        "(`untold`), which otherwise is left out. Of any other it changes nothing.",
    )


class AtlassianReaderCount(BaseModel):
    total: int
    with_account: int
    without_account: int = Field(description="They get in the day they join, by their address.")
    below_level: int = Field(
        description="Of `with_account`, those whose clearance is under the level chosen for it: "
        "they will not read it here."
    )
    some: int = Field(
        default=0,
        description="Not in `total`: who does not read the whole project and reads some issues of "
        "it, those they reported, have in charge or are named in.",
    )


class AtlassianEarlierProject(BaseModel):
    project_id: uuid.UUID
    name: str | None = Field(description="Null when the caller does not see it.")
    trashed: bool = Field(description="In the trash: this space or project is left out.")


class AtlassianTarget(BaseModel):
    project_id: uuid.UUID
    state: Literal["waiting", "running", "done", "skipped"]
    skipped: str | None = Field(description="Why it is left out: `trashed`.")


class AtlassianPlace(BaseModel):
    """A space of Confluence or a project of Jira."""

    id: str = Field(description="Its id in the source.")
    key: str
    name: str
    personal: bool
    archived: bool
    elements: int = Field(description="Pages or issues.")
    counts: dict[str, int] = Field(description="What is in it, by kind.")
    restricted: int = Field(description="Pages or issues kept for some of its readers.")
    nobody: int = Field(description="Pages or issues nobody could ever open here: left out.")
    everyone: bool = Field(description="Everybody with an account read it.")
    untold: bool = Field(
        description="The backup does not say who read it. It is left out, unless the choice says "
        "that it was `open`, or one of its groups is matched to one of here."
    )
    readers_if_open: int | None = Field(
        default=None,
        description="How many members would read it if it were `open`, at the level chosen: to "
        "be told before they are let in. Null when it cannot be opened, or once the import is "
        "confirmed.",
    )
    extra_if_open: int | None = Field(
        default=None,
        description="Of `readers_if_open`, how many the backup does not say that read it there.",
    )
    readers: AtlassianReaderCount | None = Field(
        default=None, description="Who read it. Null once the import is confirmed."
    )
    choice: AtlassianPlaceChoice | None = Field(description="Null: it is left out.")
    earlier: AtlassianEarlierProject | None = Field(
        description="The project an earlier import made for it: this one adds what is new."
    )
    target: AtlassianTarget | None = Field(description="Where it goes, once confirmed.")


class AtlassianLoss(BaseModel):
    code: str
    state: OutcomeState
    count: int
    text: str = Field(description="What it means, in the language of the request.")


class AtlassianPeopleCounts(BaseModel):
    total: int
    matched: int
    by_hand: int
    without_account: int
    inactive: int


class AtlassianGroupSuggestion(BaseModel):
    id: uuid.UUID
    name: str


class AtlassianGroup(BaseModel):
    """A group the backup names without saying who is in it."""

    name: str
    group_id: uuid.UUID | None = Field(
        description="The group of here the admin said it is: who is in it when the import is "
        "confirmed reads what the group read there. Null: it lets nobody in."
    )
    suggested: AtlassianGroupSuggestion | None = Field(
        description="A group of here with the same name. Nothing says that they are the same "
        "people: it counts for nothing until it is chosen."
    )


class AtlassianUnsaidPeople(BaseModel):
    """The people a backup names without saying who of them had left or could log in."""

    total: int
    with_account: int = Field(description="Those who have an account here with the same address.")
    active: bool = Field(
        description="Whether the admin said that they all could still log in (`people_active`). "
        "Until then none of them comes in by address."
    )


class AtlassianLookedAt(BaseModel):
    converted: int = Field(description="The pages or issues converted, taken from all the places.")
    texts: int = Field(description="The pages or issues of the whole backup.")


class AtlassianAnalysis(BaseModel):
    product_version: str | None
    scope: str = Field(description="`site`, or `space` for the export of one space.")
    base_url: str | None
    taken_at: datetime | None
    counts: dict[str, int]
    people_counts: AtlassianPeopleCounts | None = Field(
        description="Null once the import is confirmed."
    )
    unsaid_people: AtlassianUnsaidPeople | None = Field(
        default=None,
        description="A question for the admin, when the backup does not say who could still log "
        "in, as that of one space. Null when it says it, and once the import is confirmed.",
    )
    places: list[AtlassianPlace]
    groups: list[AtlassianGroup] = Field(
        description="The groups to match by hand. Empty once the import is confirmed."
    )
    losses: list[AtlassianLoss] = Field(
        description="What does not come across as it was: what the backup leaves out, and what an "
        "import of all of it would lose or change."
    )
    looked_at: AtlassianLookedAt | None = Field(
        default=None,
        description="Set when the backup was too large to convert every text before the choices: "
        "the losses inside the texts are then counted on a part of them, and may be more.",
    )
    to_accept: list[str] = Field(
        description="Codes of losses that may open something to more people than there: the "
        "import can be confirmed once each is accepted."
    )


class AtlassianProgress(BaseModel):
    phase: str | None
    place: str | None = Field(default=None, description="The id of the space or project it is in.")
    done: int
    total: int


class AtlassianImportSummary(BaseModel):
    """What every admin of the workspace sees of an import."""

    id: uuid.UUID
    product: Product | None
    state: AtlassianImportState
    created_at: datetime
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    finished_at: datetime | None
    mine: bool = Field(description="Whether the caller started it, and can open it.")
    can_remove: bool


class AtlassianImportOut(AtlassianImportSummary):
    workspace_id: uuid.UUID
    file_name: str
    size_bytes: int
    reading: AtlassianReading
    analysis: AtlassianAnalysis | None = Field(description="Null while the backup is read.")
    progress: AtlassianProgress | None
    report: dict[str, dict[OutcomeState, int]] = Field(
        description="Once it is done, the elements of the source by kind and what became of them."
    )
    kept: dict[str, int] = Field(
        description="Once it is removed, what stayed because somebody had changed it, by kind."
    )
    error: str | None = Field(description="Why it stopped, as a code.")
    can_resume: bool
    parity: Literal["none", "making", "ready", "failed"] = Field(
        description="The signed document that counts again what came in, made after the import."
    )


class AtlassianPerson(BaseModel):
    id: str
    name: str
    username: str
    email: str | None
    active: bool
    user_id: uuid.UUID | None = Field(
        description="The member what they wrote is attributed to. Null: it keeps their name."
    )
    matched_by: Literal["address", "hand"] | None


class AtlassianPeoplePage(BaseModel):
    items: list[AtlassianPerson]
    total: int


class AtlassianReaderOut(BaseModel):
    id: str
    name: str
    user_id: uuid.UUID | None = Field(description="Null: they have no account here yet.")
    below_level: bool = Field(
        description="Their clearance is under the level chosen for the place: they will not read "
        "it here."
    )


class AtlassianReadersPage(BaseModel):
    items: list[AtlassianReaderOut]
    total: int


class AtlassianOnPage(BaseModel):
    id: uuid.UUID
    title: str


class AtlassianOutcomeOut(BaseModel):
    kind: str
    source_id: str
    place: str | None
    state: OutcomeState
    code: str | None
    text: str
    detail: dict[str, Any]
    page_id: uuid.UUID | None = Field(description="The page it is, when the caller may read it.")
    title: str | None
    on_page: AtlassianOnPage | None = Field(
        description="Of what is not a page: the one it is on, or the database a field is of, when "
        "the caller may read it."
    )
    name: str | None = Field(
        description="Of a file, a field, a person or a space, as it is called here, when the "
        "caller may know it. A space that was left out has the name it had in the source."
    )


class AtlassianReportPage(BaseModel):
    items: list[AtlassianOutcomeOut]
    next: uuid.UUID | None = Field(description="Pass it as `after` for what follows.")


class AtlassianTotal(BaseModel):
    kind: str
    state: OutcomeState
    code: str | None
    count: int
    text: str


# --- What comes in ----------------------------------------------------------


class AtlassianFromServer(AtlassianReading):
    name: str = Field(min_length=1, max_length=1024)
    files: str | None = Field(
        default=None,
        max_length=1024,
        description="The folder or ZIP with the attachments, when they are not in the backup.",
    )


class AtlassianChoices(BaseModel):
    model_config = ConfigDict(extra="forbid")

    people: dict[str, uuid.UUID | None] = Field(
        default={}, max_length=50_000, description="By id in the source; null leaves a name."
    )
    places: dict[str, AtlassianPlaceChoice | None] = Field(
        default={}, max_length=20_000, description="By id in the source; null leaves it out."
    )
    groups: dict[str, uuid.UUID | None] = Field(
        default={},
        max_length=5_000,
        description="By name in the source, of `analysis.groups`: a group of the workspace.",
    )
    parity: bool | None = Field(
        default=None, description="Whether to make the document of parity after the import."
    )
    people_active: bool | None = Field(
        default=None,
        description="Of a backup with `unsaid_people`: that all of them could still log in there. "
        "Until it is said none of them comes in, neither now nor when they join.",
    )
    accept: list[Literal["restriction.unknown_page"]] = Field(
        default=[], max_length=10, description="What of `to_accept` the caller knows and accepts."
    )


# --- Who may ----------------------------------------------------------------


async def _import(
    import_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImport:
    return await service.get(session, principal, import_id)


async def _any_import(
    import_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImport:
    return await service.get(session, principal, import_id, own=False)


OwnImport = Annotated[AtlassianImport, Depends(_import)]
AnyImport = Annotated[AtlassianImport, Depends(_any_import)]


def _analyzed(row: OwnImport) -> AtlassianImport:
    """One that waits for the choices: who is who is not kept longer than that."""
    if row.state is not AtlassianImportState.ANALYZED or row.analysis is None:
        raise service.not_waiting()
    return row


AnalyzedImport = Annotated[AtlassianImport, Depends(_analyzed)]
AsAdmin = Annotated[
    permissions.WorkspaceAccess, Depends(permissions.require_workspace_role(Role.ADMIN))
]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
Words = Annotated[str | None, Query(max_length=200)]


def _reject_oversized_body(request: Request) -> None:
    length = request.headers.get("content-length")
    limit = service.upload_limit_bytes()
    if (
        length
        and length.isascii()
        and length.isdigit()
        and int(length) > limit + _MULTIPART_OVERHEAD
    ):
        raise storage.too_large_error(limit)


# --- How it looks -----------------------------------------------------------


async def _summary(
    session: SessionDep, principal: SessionPrincipalDep, row: AtlassianImport
) -> AtlassianImportSummary:
    name = await session.scalar(select(User.name).where(User.id == row.created_by_id))
    return AtlassianImportSummary(
        id=row.id,
        product=row.product,
        state=row.state,
        created_at=row.created_at,
        created_by_id=row.created_by_id,
        created_by_name=name,
        finished_at=row.finished_at,
        mine=row.created_by_id == principal.user_id,
        can_remove=bool(row.targets)
        and row.state not in (AtlassianImportState.REMOVING, AtlassianImportState.REMOVED),
    )


async def _out(
    session: SessionDep, principal: SessionPrincipalDep, row: AtlassianImport
) -> AtlassianImportOut:
    summary = await _summary(session, principal, row)
    return AtlassianImportOut(
        **summary.model_dump(),
        workspace_id=row.workspace_id,
        file_name=row.file_name,
        size_bytes=row.size_bytes,
        reading=AtlassianReading(**row.reading),
        analysis=await _analysis(session, principal, row) if row.analysis is not None else None,
        progress=AtlassianProgress(**row.progress) if row.progress else None,
        report={kind: counts for kind, counts in row.report.items() if kind != "kept"},
        kept=row.report.get("kept", {}),
        error=row.error,
        can_resume=row.state is AtlassianImportState.FAILED
        and row.analysis is not None
        and (row.archive_id is not None or row.server_path is not None),
        parity=(row.parity or {}).get("state", "none"),
    )


# What of a place goes out as it is in the analysis.
_OF_PLACE = (
    "id",
    "key",
    "name",
    "personal",
    "archived",
    "elements",
    "counts",
    "restricted",
)


async def _analysis(
    session: SessionDep, principal: SessionPrincipalDep, row: AtlassianImport
) -> AtlassianAnalysis:
    analysis, choices, directory = row.analysis, row.choices["places"], None
    if row.state is AtlassianImportState.ANALYZED:
        directory = await screens.Directory.of(session, row)
        members = await screens.Members.of(session, row)
    earlier = await screens.earlier_projects(session, principal, row)
    said = service.unsaid(row) and row.choices.get("people_active", False)
    return AtlassianAnalysis(
        product_version=analysis["product_version"],
        scope=analysis["scope"],
        base_url=analysis["base_url"],
        taken_at=analysis["taken_at"],
        counts=analysis["counts"],
        people_counts=screens.people_counts(directory, row.choices["people"])
        if directory
        else None,
        unsaid_people=screens.unsaid_people(row, directory) if directory else None,
        places=[
            AtlassianPlace(
                **_readers(directory, members, place, _level_of(choices, place["id"]))
                if directory
                else {},
                **{name: place[name] for name in _OF_PLACE},
                nobody=place.get("nobody_said", place["nobody"]) if said else place["nobody"],
                everyone=place["viewers"]["everyone"],
                untold=directory.untold(place["viewers"])
                if directory
                else place["viewers"]["untold"],
                choice=choices.get(place["id"]),
                earlier=earlier.get(place["id"]),
                target=_target(row, place["id"]),
            )
            for place in analysis["places"]
        ],
        groups=await screens.groups(session, row) if directory else [],
        losses=[
            AtlassianLoss(**one, text=code_text(one["code"], language.current()))
            for one in analysis["losses"]
        ],
        looked_at=analysis.get("looked_at"),
        to_accept=service.to_accept(row),
    )


def _level_of(choices: Mapping[str, Any], place_id: str) -> int:
    return choices.get(place_id, {}).get("level_rank", 0)


def _readers(
    directory: screens.Directory,
    members: screens.Members,
    place: Mapping[str, Any],
    level_rank: int,
) -> dict[str, Any]:
    viewers = place["viewers"]
    found = {"readers": screens.readers_count(directory, viewers, members, level_rank)}
    opened = screens.if_open(directory, viewers, members, level_rank)
    if opened is not None:
        found["readers_if_open"], found["extra_if_open"] = opened
    return found


def _target(row: AtlassianImport, place_id: str) -> AtlassianTarget | None:
    target = row.targets.get(place_id)
    if target is None:
        return None
    skipped, state = target.get("skipped"), "waiting"
    if skipped:
        state = "skipped"
    elif target.get("done") or row.state is AtlassianImportState.DONE:
        state = "done"
    elif (row.progress or {}).get("place") == place_id:
        state = "running"
    return AtlassianTarget(project_id=uuid.UUID(target["project_id"]), state=state, skipped=skipped)


# --- Routes -----------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/atlassian-imports/start", responses=responses(403, 404))
async def start_atlassian_import(access: AsAdmin, principal: SessionPrincipalDep) -> AtlassianStart:
    """Where a backup may come from: how large an upload may be, and what the operator of the
    server left for this workspace."""
    folder, files = await service.server_files(access.workspace_id)
    return AtlassianStart(
        max_mb=service.upload_limit_bytes() // 2**20,
        folder=folder,
        backups=[
            AtlassianBackupFile(
                name=file.name,
                size_bytes=file.size_bytes,
                modified_at=datetime.fromtimestamp(file.modified_at, UTC),
            )
            for file in files
            if file.size_bytes is not None
        ],
        folders=[file.name for file in files if file.size_bytes is None],
    )


@router.post(
    "/workspaces/{workspace_id}/atlassian-imports",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 413, 422),
    dependencies=[Depends(_reject_oversized_body)],
)
async def create_atlassian_import(
    file: UploadFile,
    access: AsAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
    timezone: Annotated[str | None, Form(max_length=64, description=_TIMEZONE)] = None,
    nested_groups: Annotated[bool | None, Form(description=_NESTED)] = None,
) -> AtlassianImportOut:
    """Upload a backup of Confluence or Jira. A job reads it (`analyzing`, then `analyzed`):
    nothing is written until it is confirmed."""
    row = await service.create(
        session, access, file, timezone=timezone, nested_groups=nested_groups
    )
    await session.commit()
    return await _out(session, principal, row)


@router.post(
    "/workspaces/{workspace_id}/atlassian-imports/from-server",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 404, 422),
)
async def create_atlassian_import_from_server(
    payload: AtlassianFromServer,
    access: AsAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> AtlassianImportOut:
    """As an upload, of a file or a folder the operator left on the server. It is only read."""
    row = await service.create_from_server(session, access, **payload.model_dump())
    await session.commit()
    return await _out(session, principal, row)


@router.get("/workspaces/{workspace_id}/atlassian-imports", responses=responses(403, 404))
async def list_atlassian_imports(
    access: AsAdmin, principal: SessionPrincipalDep, session: SessionDep
) -> list[AtlassianImportSummary]:
    """The imports of the workspace, newest first. What is in one is only for who started it."""
    return [
        await _summary(session, principal, row)
        for row in await service.list_imports(session, access.workspace_id)
    ]


@router.get("/atlassian-imports/{import_id}", responses=responses(404))
async def get_atlassian_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """What is in the backup, the choices, the progress and what came in."""
    return await _out(session, principal, row)


@router.post("/atlassian-imports/{import_id}/read-again", responses=responses(404, 409, 422))
async def read_atlassian_import_again(
    payload: AtlassianReading, row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """Read the backup again (`analyzing`) with another time zone, or counting its groups in
    another way. What was chosen stays."""
    await service.read_again(session, row, **payload.model_dump())
    await session.commit()
    return await _out(session, principal, row)


@router.get("/atlassian-imports/{import_id}/people", responses=responses(404, 409, 422))
async def list_atlassian_people(
    row: AnalyzedImport,
    session: SessionDep,
    q: Words = None,
    only: screens.PersonFilter | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> AtlassianPeoplePage:
    """The people of the backup, by name, with the member each one is matched to."""
    directory = await screens.Directory.of(session, row)
    found = screens.people(directory, row.choices["people"], q=q, only=only)
    return AtlassianPeoplePage(items=found[offset : offset + limit], total=len(found))


@router.get(
    "/atlassian-imports/{import_id}/places/{place_id}/readers",
    responses=responses(404, 409, 422),
)
async def list_atlassian_readers(
    place_id: str,
    row: AnalyzedImport,
    session: SessionDep,
    q: Words = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> AtlassianReadersPage:
    """Who read a space or a project, and who of them has an account here. Of one that is open
    to everyone, everybody of the source."""
    viewers = next(
        (place["viewers"] for place in row.analysis["places"] if place["id"] == place_id), None
    )
    if viewers is None:
        raise service.not_found()
    found = screens.readers(
        await screens.Directory.of(session, row),
        viewers,
        await screens.Members.of(session, row),
        _level_of(row.choices["places"], place_id),
        q=q,
    )
    return AtlassianReadersPage(items=found[offset : offset + limit], total=len(found))


@router.patch("/atlassian-imports/{import_id}", responses=responses(403, 404, 409, 422))
async def update_atlassian_import(
    payload: AtlassianChoices, row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """Match people to members and choose the spaces or projects; what is not named stays as
    it is. A match by hand gives what they wrote an author, and opens nothing to them."""
    await service.change(
        session,
        principal,
        row,
        people=payload.people,
        places={
            key: place.model_dump(exclude_none=True) if place else None
            for key, place in payload.places.items()
        },
        groups=payload.groups,
        accept=payload.accept,
        people_active=payload.people_active,
        parity=payload.parity,
    )
    await session.commit()
    return await _out(session, principal, row)


@router.post("/atlassian-imports/{import_id}/confirm", responses=responses(403, 404, 409, 422))
async def confirm_atlassian_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """Bring in what was chosen, in the background. One that failed goes on from there."""
    await service.confirm(session, principal, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/atlassian-imports/{import_id}/cancel", responses=responses(404, 409))
async def cancel_atlassian_import(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """Drop an import that brought nothing in, with its backup."""
    await service.cancel(session, row)
    await session.commit()
    return await _out(session, principal, row)


@router.get("/atlassian-imports/{import_id}/report", responses=responses(404, 422))
async def list_atlassian_outcomes(
    row: OwnImport,
    principal: SessionPrincipalDep,
    session: SessionDep,
    kind: Annotated[str | None, Query(max_length=24)] = None,
    state: OutcomeState | None = None,
    code: Annotated[str | None, Query(max_length=64)] = None,
    place: Annotated[str | None, Query(max_length=255)] = None,
    q: Words = None,
    after: uuid.UUID | None = None,
    limit: Limit = 50,
) -> AtlassianReportPage:
    """What became of each element of the source. ``q``: the start of its id there, or words of
    the title of a page the caller may read."""
    items, following = await screens.outcomes(
        session,
        principal,
        row,
        kind=kind,
        state=state,
        code=code,
        place=place,
        q=q,
        after=after,
        limit=limit,
    )
    words = language.current()
    return AtlassianReportPage(
        items=[AtlassianOutcomeOut(**one, text=code_text(one["code"], words)) for one in items],
        next=following,
    )


@router.get("/atlassian-imports/{import_id}/report/totals", responses=responses(404))
async def list_atlassian_totals(row: OwnImport, session: SessionDep) -> list[AtlassianTotal]:
    """The outcomes counted by kind, state and code."""
    words = language.current()
    return [
        AtlassianTotal(**one, text=code_text(one["code"], words))
        for one in await screens.totals(session, row)
    ]


@router.get("/atlassian-imports/{import_id}/changed-here", responses=responses(404))
async def count_atlassian_changes(row: OwnImport, session: SessionDep) -> dict[str, int]:
    """What somebody changed or commented here since, by kind: removing the import leaves it,
    with the pages that hold it."""
    return await screens.changed_here(session, row)


@router.get(
    "/atlassian-imports/{import_id}/parity",
    response_class=StreamingResponse,
    responses={
        200: {"description": "A ZIP.", "content": {"application/zip": {}}},
        **responses(404),
    },
)
async def download_atlassian_parity(row: OwnImport, session: SessionDep) -> StreamingResponse:
    """The document of parity: a page to read, the same as data, signed, with a line for each
    element of the source, and the program that checks it without Syna."""
    file = await session.get(Attachment, row.parity_file_id) if row.parity_file_id else None
    if file is None:
        raise service.not_found()
    return await content_response(file)


@router.post("/atlassian-imports/{import_id}/parity", responses=responses(404, 409))
async def make_atlassian_parity(
    row: OwnImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportOut:
    """Make the document again after it failed, while the backup is still there."""
    await service.make_parity(session, row)
    await session.commit()
    return await _out(session, principal, row)


@router.post("/atlassian-imports/{import_id}/remove", responses=responses(404, 409))
async def remove_atlassian_import(
    row: AnyImport, principal: SessionPrincipalDep, session: SessionDep
) -> AtlassianImportSummary:
    """Delete for good what the import brought in and nobody changed, in the background. Any
    admin may."""
    await service.remove(session, row)
    await session.commit()
    return await _summary(session, principal, row)
