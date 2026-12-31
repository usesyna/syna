"""Databases: schema, views, rows, queries, templates and CSV."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, permissions
from syna.auth.principal import PrincipalDep
from syna.databases import (
    ai_fill,
    calculations,
    carrying,
    csvio,
    formula,
    invited,
    merging,
    places,
    presets,
    project_map,
    rows,
    service,
    spreadsheet,
    status_rules,
    synced,
    views,
)
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    RowAccess,
    conflict,
    get_database,
    get_row,
    not_found,
)
from syna.databases.assigned import (
    AssignedTask,
    TaskCursor,
    TaskFacet,
    TaskFeed,
    assigned_rows,
    task_facets,
    task_feed,
)
from syna.databases.calendar import router as calendar_router
from syna.databases.compute import Computer
from syna.databases.form_routes import router as form_router
from syna.databases.models import DatabaseTemplate, DatabaseView
from syna.databases.properties import Property, Schema, invalid
from syna.databases.query import QuerySpec, query
from syna.databases.schemas import (
    DatabaseBulkOutcome,
    DatabaseBulkRestore,
    DatabaseBulkTrash,
    DatabaseBulkTrashOutcome,
    DatabaseBulkUpdate,
    DatabaseCalculationQuery,
    DatabaseCalculations,
    DatabaseCarry,
    DatabaseCarryIn,
    DatabaseCarryOut,
    DatabaseCreate,
    DatabaseFormulaCheck,
    DatabaseFormulaCheckResult,
    DatabaseImport,
    DatabaseImportOutcome,
    DatabaseLinkablePage,
    DatabaseMerge,
    DatabaseMoves,
    DatabaseMovesQuery,
    DatabaseOut,
    DatabasePropertyConversion,
    DatabasePropertyConvert,
    DatabasePropertyCreate,
    DatabasePropertyFill,
    DatabasePropertyFilling,
    DatabasePropertyMove,
    DatabasePropertyOut,
    DatabasePropertyUndoConversion,
    DatabasePropertyUpdate,
    DatabaseQueries,
    DatabaseQuery,
    DatabaseQueryResult,
    DatabaseRowChangeOut,
    DatabaseRowChanges,
    DatabaseRowCreate,
    DatabaseRowDetail,
    DatabaseRowFilled,
    DatabaseRowMove,
    DatabaseRowRevision,
    DatabaseRowText,
    DatabaseRowTrashCondition,
    DatabaseRowUpdate,
    DatabaseRowUpdateResult,
    DatabaseSummary,
    DatabaseTemplateCreate,
    DatabaseTemplateFromRow,
    DatabaseTemplateOut,
    DatabaseTemplateUpdate,
    DatabaseUpdate,
    DatabaseViewCreate,
    DatabaseViewDuplicate,
    DatabaseViewMove,
    DatabaseViewOut,
    DatabaseViewUpdate,
    PlaceFound,
    SpreadsheetHistoryResult,
    SpreadsheetResult,
    SpreadsheetWrite,
    SyncableSource,
    SyncedDatabaseCreate,
)
from syna.db import ONLY_READS, SessionDep
from syna.errors import ApiError, responses
from syna.pages import display, document
from syna.pages import service as pages
from syna.pages.markdown import page_content
from syna.pages.models import Page, PageKind
from syna.pages.realtime import DocumentTooLarge, rooms
from syna.pages.template_catalog import Language
from syna.permissions import (
    Principal,
    ProjectAccess,
    WorkspaceAccess,
    access_scope_cte,
    require_project_role,
    require_workspace_role,
)
from syna.workspaces import people
from syna.workspaces.models import Role
from syna.workspaces.schemas import InvitedPerson


async def _conflict_on_deadlock() -> AsyncIterator[None]:
    """A request Postgres aborts to end a deadlock with another one answers 409: retry it.

    Two-way relations write rows of two databases, and changes of their types
    lock both: two such requests can wait on each other.
    """
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != "40P01":
            raise
        raise conflict(
            "Another change to these databases ran at the same time: try again"
        ) from error


router = APIRouter(tags=["databases"], dependencies=[Depends(_conflict_on_deadlock)])
router.include_router(form_router)
router.include_router(calendar_router)


def _database(
    minimum: Role = Role.VIEWER, *, in_trash: bool | None = False
) -> Callable[..., Awaitable[DatabaseAccess]]:
    """Dependency for routes with a ``database_id`` path parameter."""

    async def dependency(
        database_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> DatabaseAccess:
        return await get_database(session, principal, database_id, minimum, in_trash=in_trash)

    return dependency


def _row(
    minimum: Role = Role.VIEWER, *, in_trash: bool | None = False
) -> Callable[..., Awaitable[RowAccess]]:
    """Dependency for routes with a ``row_id`` path parameter."""

    async def dependency(
        row_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
    ) -> RowAccess:
        return await get_row(session, principal, row_id, minimum, in_trash=in_trash)

    return dependency


AsProjectMember = Annotated[ProjectAccess, Depends(require_project_role(Role.VIEWER))]
AsProjectEditor = Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))]
AsWorkspaceMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
ReadableDatabase = Annotated[DatabaseAccess, Depends(_database(in_trash=None))]
LiveDatabase = Annotated[DatabaseAccess, Depends(_database())]
EditableDatabase = Annotated[DatabaseAccess, Depends(_database(Role.EDITOR))]
ReadableRow = Annotated[RowAccess, Depends(_row(in_trash=None))]
EditableRow = Annotated[RowAccess, Depends(_row(Role.EDITOR))]
RestorableRow = Annotated[RowAccess, Depends(_row(Role.EDITOR, in_trash=None))]
PurgeableRow = Annotated[RowAccess, Depends(_row(Role.ADMIN, in_trash=True))]


async def _property(
    session: SessionDep, found: DatabaseAccess, prop: Property
) -> DatabasePropertyOut:
    computer = Computer(session, Reader(found.principal))
    shown = await views.visible_rollup_property(computer, Schema(found.database.properties), prop)
    shown = await status_rules.visible(session, found.principal, found.page.workspace_id, shown)
    return DatabasePropertyOut.model_validate(shown.dump())


async def _view(
    view: DatabaseView, schema: Schema, computer: Computer, project_id: uuid.UUID
) -> DatabaseViewOut:
    config = await views.visible_config(computer, schema, view.active_config, project_id=project_id)
    return DatabaseViewOut(
        id=view.id,
        database_id=view.database_id,
        name=view.name,
        layout=view.layout,
        position=view.position,
        config=config,
        filter_revision=view.filter_revision,
        has_missing_properties=views.has_missing_properties(config, schema),
        page_id=view.page_id,
        created_at=view.created_at,
        updated_at=view.updated_at,
    )


async def _template(
    session: SessionDep, principal: Principal, found: DatabaseAccess, template: DatabaseTemplate
) -> DatabaseTemplateOut:
    """A template as the caller may see it: links they cannot read are left out."""
    out = DatabaseTemplateOut.model_validate(template, from_attributes=True)
    out.values = await rows.visible_values(
        session,
        Reader(principal),
        Schema(found.database.properties),
        template.values,
        project_id=found.page.project_id,
    )
    return out


async def _database_out(
    session: SessionDep, principal: Principal, database_id: uuid.UUID
) -> DatabaseOut:
    """The database as the API returns it, read again so that it reflects the last change."""
    found = await get_database(session, principal, database_id, in_trash=None)
    page, schema = found.page, Schema(found.database.properties)
    effective, _, _ = await display.resolve(session, page)
    layout = await display.layout_default(session, page.project_id)
    computer = Computer(session, Reader(principal))
    shown = [await views.visible_rollup_property(computer, schema, prop) for prop in schema.all]
    shown = [
        await status_rules.visible(session, principal, page.workspace_id, prop) for prop in shown
    ]
    restricted_to = found.database.restricted_to
    # Only an external person knows of some alone, and they never change who it is kept for.
    known = restricted_to and await people.seen(session, principal, page.workspace_id)
    if known is not None and restricted_to:
        restricted_to = [user_id for user_id in restricted_to if uuid.UUID(user_id) in known]
    return DatabaseOut(
        id=page.id,
        workspace_id=page.workspace_id,
        project_id=page.project_id,
        parent_id=page.readable_parent_id,
        title=page.title,
        icon=page.icon,
        level_rank=page.level_rank,
        description=found.database.description,
        task_settings=found.database.task_settings or {},
        page_layout=found.database.page_layout or layout.value,
        page_layout_set=found.database.page_layout is not None,
        page_layout_default=layout,
        restricted_by=found.database.restricted_by,
        restricted_to=restricted_to,
        source=await synced.describe(session, principal, page.id),
        properties=[
            DatabasePropertyOut.model_validate(prop.dump()) for prop in shown if not prop.deleted_at
        ],
        deleted_properties=[
            DatabasePropertyOut.model_validate(prop.dump()) for prop in shown if prop.deleted_at
        ],
        schema_version=found.database.schema_version,
        views=await _views(session, found, schema),
        templates=[
            await _template(session, principal, found, t)
            for t in await rows.list_templates(session, page.id)
        ],
        role=found.access.role,
        full_width=effective.full_width,
        breadcrumbs=await pages.breadcrumbs(session, principal, page),
        created_at=page.created_at,
        updated_at=page.updated_at,
        trashed_at=page.trashed_at,
    )


def _task_zone(time_zone: str) -> str:
    try:
        return ZoneInfo(time_zone).key
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ApiError(422, "tasks.time_zone", "Unknown time zone") from exc


@router.get("/me/tasks/counts")
async def my_task_counts(
    session: SessionDep,
    principal: PrincipalDep,
    workspace_id: uuid.UUID | None = None,
    time_zone: str = "UTC",
) -> list[TaskFacet]:
    return await task_facets(
        session,
        principal,
        access_scope_cte(principal, workspace_id=workspace_id),
        _task_zone(time_zone),
    )


@router.get("/me/tasks")
async def list_my_tasks(
    session: SessionDep,
    principal: PrincipalDep,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    database_id: uuid.UUID | None = None,
    status_name: str | None = None,
    order: Literal["updated", "due"] = "updated",
    time_zone: str = "UTC",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AssignedTask]:
    return await assigned_rows(
        session,
        principal,
        access_scope_cte(principal, workspace_id=workspace_id, project_id=project_id),
        database_id=database_id,
        status_name=status_name,
        order_by_due=order == "due",
        zone=_task_zone(time_zone),
        limit=limit,
        offset=offset,
    )


@router.get("/me/tasks/feed")
async def list_my_task_feed(
    session: SessionDep,
    principal: PrincipalDep,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    database_id: uuid.UUID | None = None,
    status_name: str | None = None,
    time_zone: str = "UTC",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> TaskFeed:
    return await task_feed(
        session,
        principal,
        access_scope_cte(principal, workspace_id=workspace_id, project_id=project_id),
        database_id=database_id,
        status_name=status_name,
        zone=_task_zone(time_zone),
        limit=limit,
        cursor=TaskCursor.decode(cursor) if cursor is not None else None,
    )


# --- Databases --------------------------------------------------------------


@router.post("/projects/{project_id}/databases", status_code=status.HTTP_201_CREATED)
async def create_database(
    payload: DatabaseCreate, access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> DatabaseOut:
    """Create a database page with a title property, the given properties and a table view."""
    found = await service.create_database(
        session,
        principal,
        access,
        title=payload.title,
        icon=payload.icon,
        description=payload.description,
        parent_id=payload.parent_id,
        level_rank=payload.level_rank,
        properties=[spec.model_dump() for spec in payload.properties],
    )
    await session.commit()
    return await _database_out(session, principal, found.id)


@router.get("/projects/{project_id}/databases/map")
async def get_database_map(
    access: AsProjectMember, principal: PrincipalDep, session: SessionDep
) -> project_map.DatabaseMap:
    """The databases of the project the caller can open, with their columns, the rows the
    caller can read and the relations between them."""
    return await project_map.database_map(session, principal, access.project_id)


@router.get("/projects/{project_id}/syncable-sources")
async def list_syncable_sources(
    access: AsProjectEditor, principal: PrincipalDep, session: SessionDep
) -> list[SyncableSource]:
    """The connections whose items, imported in this project, can fill a database."""
    return await synced.available(session, principal, access)


@router.post("/projects/{project_id}/databases/synced", status_code=status.HTTP_201_CREATED)
async def create_synced_database(
    payload: SyncedDatabaseCreate,
    access: AsProjectEditor,
    principal: PrincipalDep,
    session: SessionDep,
    language: Language = "en",
) -> DatabaseOut:
    """Create a database whose rows are the items of a connection, kept up to date.

    Only items the whole project may read, up to the level of the database, become rows.
    """
    found = await synced.create(session, principal, access, payload, language=language)
    await session.commit()
    return await _database_out(session, principal, found.id)


@router.delete("/databases/{database_id}/source")
async def stop_following_source(
    database_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> DatabaseOut:
    """Stop following the source: the rows stay, and become ordinary ones."""
    await synced.stop(session, principal, database_id)
    await session.commit()
    return await _database_out(session, principal, database_id)


@router.get("/workspaces/{workspace_id}/database-presets")
async def list_database_presets(
    access: AsWorkspaceMember, language: Language = "en"
) -> list[presets.DatabasePresetOut]:
    return presets.catalog(language)


@router.post("/projects/{project_id}/databases/from-preset", status_code=status.HTTP_201_CREATED)
async def create_database_from_preset(
    payload: presets.CreateFromDatabasePreset,
    access: AsProjectEditor,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseOut:
    found = await presets.create_from_database_preset(session, principal, access, payload)
    await session.commit()
    return await _database_out(session, principal, found.id)


@router.get("/workspaces/{workspace_id}/invited-people")
async def list_invited_people(
    access: AsWorkspaceMember,
    session: SessionDep,
    ids: Annotated[
        list[uuid.UUID] | None,
        Query(max_length=200, description="Ids found in person properties, to know who they are."),
    ] = None,
) -> list[InvitedPerson]:
    """People who are invited and have not joined yet: a person property takes their id like the
    one of a member, and names the account once they join.

    Without `ids`, the people to choose from: only who can see the invitations gets them, and
    the others an empty list."""
    return await invited.people(session, access, ids)


@router.get("/workspaces/{workspace_id}/databases")
async def list_workspace_databases(
    access: AsWorkspaceMember, principal: PrincipalDep, session: SessionDep
) -> list[DatabaseSummary]:
    """Databases of the workspace the caller can open: the targets a relation can choose from."""
    found = await service.list_databases(session, principal, access.workspace_id)
    return [DatabaseSummary.model_validate(page, from_attributes=True) for page in found]


@router.get("/databases/{database_id}", dependencies=ONLY_READS)
async def get_database_detail(
    found: ReadableDatabase, principal: PrincipalDep, session: SessionDep
) -> DatabaseOut:
    return await _database_out(session, principal, found.id)


@router.patch("/databases/{database_id}")
async def update_database(
    payload: DatabaseUpdate, found: EditableDatabase, principal: PrincipalDep, session: SessionDep
) -> DatabaseOut:
    await service.update_database(session, found, payload.model_dump(exclude_unset=True))
    await session.commit()
    return await _database_out(session, principal, found.id)


# --- Properties -------------------------------------------------------------


@router.post("/databases/{database_id}/properties", status_code=status.HTTP_201_CREATED)
async def add_database_property(
    payload: DatabasePropertyCreate,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabasePropertyOut:
    prop = await service.add_property(
        session,
        principal,
        found,
        name=payload.name,
        type=payload.type,
        config=payload.config,
        before_id=payload.before_id,
    )
    await session.commit()
    return await _property(session, found, prop)


@router.patch("/databases/{database_id}/properties/{property_id}")
async def update_database_property(
    property_id: str,
    payload: DatabasePropertyUpdate,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabasePropertyOut:
    """Rename a property or change its configuration. Removed options are cleared from rows."""
    prop = await service.update_property(
        session,
        principal,
        found,
        property_id,
        name=payload.name,
        config=payload.config,
        on_page=payload.on_page,
    )
    await session.commit()
    return await _property(session, found, prop)


@router.post("/databases/{database_id}/properties/{property_id}/move")
async def move_database_property(
    property_id: str, payload: DatabasePropertyMove, found: EditableDatabase, session: SessionDep
) -> DatabasePropertyOut:
    prop = await service.move_property(session, found, property_id, payload.before_id)
    await session.commit()
    return await _property(session, found, prop)


@router.get("/databases/{database_id}/places")
async def search_places(
    query: Annotated[str, Query(min_length=2, max_length=300)],
    found: EditableDatabase,
    session: SessionDep,
    language: Annotated[str, Query(pattern=r"^[a-z]{2}(-[A-Za-z]{2})?$")] = "en",
) -> list[PlaceFound]:
    """Look an address up, to write it in a place property with its coordinates."""
    matches = await places.search(session, found, query.strip(), language)
    return [PlaceFound(name=item.name, lat=item.lat, lng=item.lng) for item in matches]


@router.post("/databases/{database_id}/properties/{property_id}/fill", status_code=202)
async def fill_database_property(
    property_id: str,
    payload: DatabasePropertyFill,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabasePropertyFilling:
    """Have a model write the property on many rows, in the background."""
    queued, remaining = await ai_fill.queue(session, principal, found, property_id, payload.row_ids)
    await session.commit()
    return DatabasePropertyFilling(queued=queued, remaining=remaining)


@router.post("/database-rows/{row_id}/fill/{property_id}")
async def fill_database_row_property(
    property_id: str, found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowFilled:
    """Have a model write one property of a row now. ``filled`` is false when the row does
    not say enough, or when the value changed meanwhile."""
    filled = await ai_fill.fill(session, principal, found.id, property_id)
    await session.commit()
    row = await _row_out(session, principal, found.id)
    return DatabaseRowFilled(filled=filled, row=row)


@router.post("/databases/{database_id}/properties/{property_id}/convert")
async def convert_database_property(
    property_id: str,
    payload: DatabasePropertyConvert,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabasePropertyConversion:
    """Change the type of a property, or preview the change with ``dry_run``."""
    outcome = await service.convert_property(
        session,
        principal,
        found,
        property_id,
        type=payload.type,
        config=payload.config,
        mapping=payload.mapping,
        dry_run=payload.dry_run,
        preview_token=payload.preview_token,
        confirm_loss=payload.confirm_loss,
    )
    await session.commit()
    return DatabasePropertyConversion(
        applied=outcome.applied,
        from_type=outcome.from_type,
        to_type=outcome.to_type,
        converted=outcome.converted,
        lost=outcome.lost,
        changed=outcome.changed,
        emptied=outcome.emptied,
        templates_lost=outcome.templates_lost,
        blocked=outcome.blocked,
        property=await _property(session, found, outcome.property),
        undo_id=outcome.undo_id,
        preview_token=outcome.preview_token,
        affected_rollups=outcome.affected_rollups,
    )


@router.post("/databases/{database_id}/properties/{property_id}/undo-conversion")
async def undo_database_property_conversion(
    property_id: str,
    payload: DatabasePropertyUndoConversion,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabasePropertyOut:
    """Restore the property type and values saved by a mapped conversion."""
    prop = await service.undo_conversion(session, principal, found, property_id, payload.undo_id)
    await session.commit()
    return await _property(session, found, prop)


UNDO_HEADER = {
    "X-Undo-Token": {"schema": {"type": "string"}},
    change_history.REPLAY_HEADER: {"schema": {"type": "string", "format": "uuid"}},
}


@router.delete(
    "/databases/{database_id}/properties/{property_id}",
    responses={200: {"headers": UNDO_HEADER}},
)
async def delete_database_property(
    property_id: str,
    found: EditableDatabase,
    session: SessionDep,
    response: Response,
    remember: bool = False,
    undo_token: str | None = None,
    replay_ids: change_history.ReplayIds = None,
    expected_schema_version: Annotated[int | None, Query(deprecated=True)] = None,
) -> DatabasePropertyOut:
    """Delete a property. It can be restored with its values for 30 days."""
    if expected_schema_version is not None and undo_token is None:
        raise change_history.changed()
    replay = (
        change_history.Replay(session, found.principal.user_id, replay_ids)
        if (remember or undo_token is not None)
        else None
    )
    prop = await service.delete_property(
        session, found, property_id, replay=replay, undo_token=undo_token
    )
    if replay is not None:
        change_history.response_headers(
            response, service.property_history_target(found, property_id), replay
        )
        await replay.save()
    await session.commit()
    return await _property(session, found, prop)


@router.post(
    "/databases/{database_id}/properties/{property_id}/restore",
    responses={200: {"headers": UNDO_HEADER}},
)
async def restore_database_property(
    property_id: str,
    found: EditableDatabase,
    session: SessionDep,
    response: Response,
    undo_token: str | None = None,
    replay_ids: change_history.ReplayIds = None,
    expected_deleted_at: Annotated[datetime | None, Query(deprecated=True)] = None,
) -> DatabasePropertyOut:
    if expected_deleted_at is not None and undo_token is None:
        raise change_history.changed()
    replay = (
        change_history.Replay(session, found.principal.user_id, replay_ids)
        if undo_token is not None
        else None
    )
    prop = await service.restore_property(
        session, found, property_id, replay=replay, undo_token=undo_token
    )
    if replay is not None:
        change_history.response_headers(
            response, service.property_history_target(found, property_id), replay
        )
        await replay.save()
    await session.commit()
    return await _property(session, found, prop)


@router.post("/databases/{database_id}/formula/check")
async def check_database_formula(
    payload: DatabaseFormulaCheck, found: ReadableDatabase
) -> DatabaseFormulaCheckResult:
    """Parse a formula and check the properties it reads, without saving anything."""
    schema = Schema(found.database.properties)
    try:
        node = formula.parse(payload.expression)
    except formula.FormulaError as error:
        return DatabaseFormulaCheckResult(
            valid=False, error=error.message, position=error.position, references=[]
        )
    references = formula.references(node)
    for name in references:
        if name == payload.property_name:
            error = "A formula cannot read its own property"
        elif schema.by_name(name) is None:
            error = f"Unknown property {name!r}"
        else:
            continue
        return DatabaseFormulaCheckResult(
            valid=False, error=error, position=None, references=references
        )
    return DatabaseFormulaCheckResult(valid=True, error=None, position=None, references=references)


# --- Views ------------------------------------------------------------------


async def _owning_database(
    session: SessionDep, principal: Principal, database_id: uuid.UUID, minimum: Role, what: str
) -> DatabaseAccess:
    """The database of something addressed by its own id, or that thing's own 404."""
    try:
        return await get_database(session, principal, database_id, minimum)
    except ApiError as error:
        if error.status_code == status.HTTP_404_NOT_FOUND:
            raise not_found(what) from None
        raise


async def _view_and_database(
    view_id: uuid.UUID,
    principal: Principal,
    session: SessionDep,
    minimum: Role,
    *,
    include_deleted: bool = False,
) -> tuple[DatabaseView, DatabaseAccess]:
    """One of a database's own views and its database. A view of a database out of the
    caller's reach is answered exactly like one that does not exist: it says nothing about
    that database."""
    view = await session.get(DatabaseView, view_id)
    if view is None or view.page_id is not None:
        raise not_found("View")
    if view.deleted_at is not None and not include_deleted:
        raise not_found("View")
    return view, await _owning_database(session, principal, view.database_id, minimum, "View")


async def _any_view_and_database(
    view_id: uuid.UUID, principal: Principal, session: SessionDep, *, edit: bool
) -> tuple[DatabaseView, DatabaseAccess]:
    """A view of a database or of a page, for reading it or changing its settings.

    The view of a page is read by those who read both the page and the database, and
    changed by the editors of the page who read the database.
    """
    view = await session.get(DatabaseView, view_id)
    if view is None or view.deleted_at is not None:
        raise not_found("View")
    if view.page_id is None:
        minimum = Role.EDITOR if edit else Role.VIEWER
        return view, await _owning_database(session, principal, view.database_id, minimum, "View")
    found = await _owning_database(session, principal, view.database_id, Role.VIEWER, "View")
    page = await pages.find_page(session, principal, view.page_id)
    if page is None or page.page.workspace_id != found.page.workspace_id:
        raise not_found("View")
    if edit:
        permissions.ensure_role(page.access, Role.EDITOR)
        if page.page.trashed_at is not None:
            raise conflict("This page is in the trash")
    return view, found


@router.get("/databases/{database_id}/views")
async def list_database_views(
    found: ReadableDatabase, session: SessionDep
) -> list[DatabaseViewOut]:
    return await _views(session, found, Schema(found.database.properties))


async def _views(
    session: SessionDep, found: DatabaseAccess, schema: Schema
) -> list[DatabaseViewOut]:
    computer = Computer(session, Reader(found.principal))
    return [
        await _view(view, schema, computer, found.page.project_id)
        for view in await views.list_views(session, found.id)
    ]


@router.post(
    "/databases/{database_id}/views",
    status_code=status.HTTP_201_CREATED,
    responses=responses(409),
)
async def create_database_view(
    payload: DatabaseViewCreate, found: LiveDatabase, session: SessionDep
) -> DatabaseViewOut:
    """Add a view to the database, or, with ``page_id``, make the view of a block in that page
    (for its editors, who need only read the database), possibly from another view."""
    if payload.page_id is not None:
        page = await pages.find_page(session, found.principal, payload.page_id)
        if page is None or page.page.workspace_id != found.page.workspace_id:
            raise not_found("Page")
        permissions.ensure_role(page.access, Role.EDITOR)
        if page.page.trashed_at is not None:
            raise conflict("This page is in the trash")
    source = None
    if payload.source_view_id is not None:
        if payload.page_id is None:
            raise invalid("Only the view of a page starts from another view: duplicate it")
        source, _ = await _any_view_and_database(
            payload.source_view_id, found.principal, session, edit=False
        )
        if source.database_id != found.id:
            raise not_found("View")
    view = await views.create_view(
        session,
        found,
        name=payload.name,
        layout=payload.layout,
        config=payload.config,
        page_id=payload.page_id,
        source=source,
        filter_revision=payload.filter_revision,
        schema_version=payload.schema_version,
    )
    await session.commit()
    return await _view(
        view,
        Schema(found.database.properties),
        Computer(session, Reader(found.principal)),
        found.page.project_id,
    )


@router.post("/database-views/{view_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_database_view(
    view_id: uuid.UUID, payload: DatabaseViewDuplicate, principal: PrincipalDep, session: SessionDep
) -> DatabaseViewOut:
    _, found = await _view_and_database(view_id, principal, session, Role.EDITOR)
    view = await views.duplicate_view(session, found, view_id, payload.name)
    out = await _view(
        view,
        Schema(found.database.properties),
        Computer(session, Reader(principal)),
        found.page.project_id,
    )
    await session.commit()
    return out


@router.get("/database-views/{view_id}")
async def get_database_view(
    view_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> DatabaseViewOut:
    """A view of a database, or the view of a database block in a page."""
    view, found = await _any_view_and_database(view_id, principal, session, edit=False)
    return await _view(
        view,
        Schema(found.database.properties),
        Computer(session, Reader(principal)),
        found.page.project_id,
    )


@router.patch("/database-views/{view_id}", responses=responses(409))
async def update_database_view(
    view_id: uuid.UUID, payload: DatabaseViewUpdate, principal: PrincipalDep, session: SessionDep
) -> DatabaseViewOut:
    """Rename, change the layout, or update the configuration of a view.

    The view of a block in a page is changed by the editors of that page.
    """
    view, found = await _any_view_and_database(view_id, principal, session, edit=True)
    view = await views.update_view(session, found, view, payload.model_dump(exclude_unset=True))
    await session.refresh(view)
    out = await _view(
        view,
        Schema(found.database.properties),
        Computer(session, Reader(principal)),
        found.page.project_id,
    )
    await session.commit()
    return out


@router.post("/database-views/{view_id}/move")
async def move_database_view(
    view_id: uuid.UUID, payload: DatabaseViewMove, principal: PrincipalDep, session: SessionDep
) -> list[DatabaseViewOut]:
    view, found = await _view_and_database(view_id, principal, session, Role.EDITOR)
    await views.move_view(session, found, view, payload.before_id)
    await session.commit()
    return await _views(session, found, Schema(found.database.properties))


@router.delete(
    "/database-views/{view_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"headers": UNDO_HEADER}},
)
async def delete_database_view(
    view_id: uuid.UUID,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
    remember: bool = False,
    undo_token: str | None = None,
    replay_ids: change_history.ReplayIds = None,
    expected_updated_at: Annotated[datetime | None, Query(deprecated=True)] = None,
) -> None:
    view, found = await _view_and_database(
        view_id, principal, session, Role.EDITOR, include_deleted=undo_token is not None
    )
    if expected_updated_at is not None and undo_token is None:
        raise change_history.changed()
    replay = (
        change_history.Replay(session, principal.user_id, replay_ids)
        if (remember or undo_token is not None)
        else None
    )
    await views.delete_view(session, found, view, replay=replay, undo_token=undo_token)
    if replay is not None:
        change_history.response_headers(response, str(view_id), replay)
        await replay.save()
    await session.commit()


@router.post(
    "/databases/{database_id}/views/{view_id}/restore",
    responses={200: {"headers": UNDO_HEADER}},
)
async def restore_database_view(
    view_id: uuid.UUID,
    found: EditableDatabase,
    session: SessionDep,
    response: Response,
    undo_token: str | None = None,
    replay_ids: change_history.ReplayIds = None,
    expected_deleted_at: Annotated[datetime | None, Query(deprecated=True)] = None,
) -> DatabaseViewOut:
    if expected_deleted_at is not None and undo_token is None:
        raise change_history.changed()
    replay = (
        change_history.Replay(session, found.principal.user_id, replay_ids)
        if undo_token is not None
        else None
    )
    view = await views.restore_view(session, found, view_id, replay=replay, undo_token=undo_token)
    if replay is not None:
        change_history.response_headers(response, str(view_id), replay)
        await replay.save()
    await session.refresh(view)
    out = await _view(
        view,
        Schema(found.database.properties),
        Computer(session, Reader(found.principal)),
        found.page.project_id,
    )
    await session.commit()
    return out


# --- Query ------------------------------------------------------------------


async def _run_query(
    payload: DatabaseQuery, found: DatabaseAccess, principal: Principal, session: SessionDep
) -> DatabaseQueryResult:
    result = await query(
        session,
        principal,
        found,
        QuerySpec(
            view_id=payload.view_id,
            page_id=payload.page_id,
            filter=payload.filter,
            filter_mode=payload.filter_mode,
            narrow=payload.narrow,
            sorts=[sort.model_dump() for sort in payload.sorts]
            if payload.sorts is not None
            else None,
            group_by=payload.group_by,
            group_dates_by=payload.group_dates_by,
            within=payload.within.model_dump() if payload.within is not None else None,
            roots_by=payload.roots_by,
            use_view_group="group_by" not in payload.model_fields_set,
            group=payload.group.model_dump() if payload.group is not None else None,
            search=payload.search,
            cursor=payload.cursor,
            limit=payload.limit,
            chart_only=payload.chart_only,
            chart_bucket=payload.chart_bucket,
        ),
    )
    from syna.automations.row_history import pending_for_rows

    pending = await pending_for_rows(session, principal, found, [row["id"] for row in result.rows])
    for row in result.rows:
        if row["id"] in pending:
            row["automation_suggestions"] = pending[row["id"]]
    return DatabaseQueryResult(
        rows=result.rows,
        users=[
            {"id": user, "name": name, "invited": user in result.invited}
            for user, name in result.users.items()
        ],
        total=result.total,
        next_cursor=result.next_cursor,
        groups=result.groups,
        chart=result.chart,
        filter_revision=result.filter_revision,
    )


@router.post("/databases/{database_id}/query", dependencies=ONLY_READS)
async def query_database(
    payload: DatabaseQuery, found: LiveDatabase, principal: PrincipalDep, session: SessionDep
) -> DatabaseQueryResult:
    """Run a view, or an ad-hoc filter and sorts, over the rows the caller can read.

    Rows come one page at a time: pass ``next_cursor`` back as ``cursor``.
    Totals and group counts only count readable rows.
    """
    return await _run_query(payload, found, principal, session)


@router.post("/databases/{database_id}/queries")
async def query_database_together(
    payload: DatabaseQueries, found: LiveDatabase, principal: PrincipalDep, session: SessionDep
) -> list[DatabaseQueryResult]:
    """Several queries at once, answered in their order: the columns of a board, which would
    otherwise be a request each. One that fails fails them all."""
    return [await _run_query(item, found, principal, session) for item in payload.queries]


@router.get("/databases/{database_id}/query", dependencies=ONLY_READS)
async def query_database_by_get(
    found: LiveDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    query_json: Annotated[
        str | None,
        Query(
            alias="q",
            max_length=20_000,
            description="The body of the POST variant as JSON, for read-only tokens.",
        ),
    ] = None,
) -> DatabaseQueryResult:
    """The same as the POST variant, for clients limited to reading (read-only tokens)."""
    try:
        payload = DatabaseQuery.model_validate_json(query_json or "{}")
    except ValidationError as error:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "database.invalid_query",
            "q is not a valid query",
        ) from error
    return await _run_query(payload, found, principal, session)


async def _run_calculations(
    payload: DatabaseCalculationQuery,
    found: DatabaseAccess,
    principal: Principal,
    session: SessionDep,
) -> DatabaseCalculations:
    result = await calculations.calculate(
        session,
        principal,
        found,
        QuerySpec(
            view_id=payload.view_id,
            page_id=payload.page_id,
            filter=payload.filter,
            filter_mode=payload.filter_mode,
            narrow=payload.narrow,
            search=payload.search,
            group_by=payload.group_by,
            group_dates_by=payload.group_dates_by,
            within=payload.within.model_dump() if payload.within is not None else None,
            use_view_group="group_by" not in payload.model_fields_set,
        ),
        payload.calculations,
    )
    return DatabaseCalculations(
        total=result.total,
        results=result.results,
        groups=result.groups,
        filter_revision=result.filter_revision,
    )


@router.post("/databases/{database_id}/calculations")
async def calculate_database(
    payload: DatabaseCalculationQuery,
    found: LiveDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseCalculations:
    """The calculations shown under the columns of a view, for the rows it matches.

    Only rows and values the caller can read are used. A calculation that would
    take too much has no value and the code `too_large`: never a partial number.
    """
    return await _run_calculations(payload, found, principal, session)


@router.get("/databases/{database_id}/calculations")
async def calculate_database_by_get(
    found: LiveDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    query_json: Annotated[
        str | None,
        Query(
            alias="q",
            max_length=20_000,
            description="The body of the POST variant as JSON, for read-only tokens.",
        ),
    ] = None,
) -> DatabaseCalculations:
    """The same as the POST variant, for clients limited to reading (read-only tokens)."""
    try:
        payload = DatabaseCalculationQuery.model_validate_json(query_json or "{}")
    except ValidationError as error:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "database.invalid_query",
            "q is not a valid query",
        ) from error
    return await _run_calculations(payload, found, principal, session)


# --- Rows -------------------------------------------------------------------


async def _row_out(
    session: SessionDep, principal: Principal, row_id: uuid.UUID
) -> DatabaseRowDetail:
    found = await get_row(session, principal, row_id, in_trash=None)
    return await rows.row_detail(session, found)


@router.post("/databases/{database_id}/rows", status_code=status.HTTP_201_CREATED)
async def create_database_row(
    payload: DatabaseRowCreate,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseRowDetail:
    row_id = await rows.create_row(
        session,
        principal,
        found,
        title=payload.title,
        icon=payload.icon,
        values=payload.values,
        level_rank=payload.level_rank,
        template_id=payload.template_id,
        before_id=payload.before_id,
    )
    row = await _row_out(session, principal, row_id)
    await session.commit()
    return row


@router.get("/database-rows/{row_id}")
async def get_database_row(
    found: ReadableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowDetail:
    """A row with its cells. Its body is the content of the page with the same id."""
    return await _row_out(session, principal, found.id)


@router.get("/database-rows/{row_id}/changes")
async def list_database_row_changes(
    found: ReadableRow,
    session: SessionDep,
    before: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> DatabaseRowChanges:
    """What was changed in an imported row before it was here, the latest first. ``before``:
    ``next_before`` of the page read last."""
    changes, more = await rows.imported_changes(session, found.id, before=before, limit=limit)
    return DatabaseRowChanges(
        changes=[DatabaseRowChangeOut.model_validate(one, from_attributes=True) for one in changes],
        next_before=changes[-1].id if more else None,
    )


@router.patch("/database-rows/{row_id}")
async def update_database_row(
    payload: DatabaseRowUpdate, found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowUpdateResult:
    """Change values, the title or the icon.

    ``base_version`` is the version the caller read: when the row changed since,
    nothing is written and the answer is 409.
    """
    changes = payload.model_dump(exclude_unset=True)
    kwargs: dict[str, Any] = {}
    if "icon" in changes:
        kwargs["icon"] = changes["icon"]
    previous = await rows.update_row(
        session,
        principal,
        found,
        values=payload.values,
        title=payload.title,
        base_version=payload.base_version,
        base_schema_version=payload.base_schema_version,
        **kwargs,
    )
    row = await _row_out(session, principal, found.id)
    await session.commit()
    return DatabaseRowUpdateResult(**row.model_dump(), previous=previous)


@router.post("/database-rows/{row_id}/move")
async def move_database_row(
    payload: DatabaseRowMove, found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowDetail:
    """Place the row before or after another one in the manual order, or last."""
    await rows.move_row(
        session, principal, found, before_id=payload.before_id, after_id=payload.after_id
    )
    await session.commit()
    return await _row_out(session, principal, found.id)


@router.get("/database-rows/{row_id}/carry-over")
async def preview_carry_over(
    found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseCarry:
    """The open tasks that closing this row, such as a sprint, would carry over."""
    return await carrying.preview(session, principal, found)


@router.post("/database-rows/{row_id}/carry-over")
async def close_and_carry_over(
    payload: DatabaseCarryIn, found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseCarryOut:
    """Close a row, such as a sprint, and move its open tasks to the next one."""
    row_id, carried = await carrying.close_and_carry(session, principal, found, payload.into_id)
    await session.commit()
    return DatabaseCarryOut(row_id=row_id, carried=carried)


@router.post("/database-rows/{row_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_database_row(
    found: EditableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowDetail:
    """Copy the row, as the caller sees it, right after it: title, values, cover and body."""
    await rooms.flush(found.id)
    database = await get_database(session, principal, found.database_id, Role.EDITOR)
    row_id = await rows.duplicate_row(session, principal, found, database)
    await session.commit()
    return await _row_out(session, principal, row_id)


@router.delete(
    "/database-rows/{row_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        204: {
            "headers": {
                "X-Trashed-At": {
                    "description": "Trash timestamp for this operation.",
                    "schema": {"type": "string", "format": "date-time"},
                },
                **UNDO_HEADER,
            }
        }
    },
)
async def trash_database_row(
    found: EditableRow,
    session: SessionDep,
    condition: Annotated[DatabaseRowTrashCondition, Query()],
    response: Response,
    replay_ids: change_history.ReplayIds = None,
) -> None:
    """Move the row to the trash, optionally requiring an unchanged row with no descendants."""
    expected = None
    if condition.model_fields_set - {"remember", "undo_token"}:
        if (
            condition.expected_version is None
            or condition.expected_updated_at is None
            or condition.expected_level_rank is None
        ):
            raise ApiError(422, "database.invalid", "Pass the complete row revision")
        expected = DatabaseRowRevision(
            version=condition.expected_version,
            updated_at=condition.expected_updated_at,
            level_rank=condition.expected_level_rank,
            position=condition.expected_position,
        )
        await rooms.flush(found.id)
    if condition.undo_token is not None:
        await rooms.flush(found.id)
    replay = (
        change_history.Replay(session, found.principal.user_id, replay_ids)
        if (condition.remember or condition.undo_token is not None)
        else None
    )
    trashed, trashed_at = await rows.trash_row(
        session,
        found,
        expected=expected,
        undo_token=condition.undo_token,
        replay=replay,
    )
    if replay is not None:
        change_history.response_headers(response, str(found.id), replay)
        await replay.save()
    await session.commit()
    rooms.recheck(trashed)
    if trashed_at is not None:
        response.headers["X-Trashed-At"] = trashed_at.isoformat()


@router.post(
    "/database-rows/{row_id}/restore",
    responses={200: {"headers": UNDO_HEADER}},
)
async def restore_database_row(
    found: RestorableRow,
    principal: PrincipalDep,
    session: SessionDep,
    response: Response,
    expected_trashed_at: datetime | None = None,
    undo_token: str | None = None,
    replay_ids: change_history.ReplayIds = None,
) -> DatabaseRowDetail:
    replay = (
        change_history.Replay(session, principal.user_id, replay_ids)
        if undo_token is not None
        else None
    )
    await rows.restore_row(
        session,
        found,
        expected_trashed_at=expected_trashed_at,
        undo_token=undo_token,
        replay=replay,
    )
    if replay is not None:
        change_history.response_headers(response, str(found.id), replay)
        await replay.save()
    await session.commit()
    return await _row_out(session, principal, found.id)


@router.post("/database-rows/{row_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
async def purge_database_row(found: PurgeableRow, session: SessionDep) -> None:
    """Delete a trashed row for good."""
    await rows.purge_row(session, found)
    await session.commit()


@router.get("/database-rows/{row_id}/text")
async def get_database_row_text(
    found: ReadableRow, principal: PrincipalDep, session: SessionDep
) -> DatabaseRowText:
    """The row as plain text: the title, then ``Property: value`` lines."""
    return DatabaseRowText(text=await rows.row_text(session, found.id, principal=principal))


@router.post("/databases/{database_id}/rows/spreadsheet")
async def write_spreadsheet(
    payload: SpreadsheetWrite,
    found: EditableDatabase,
    session: SessionDep,
    replay_ids: change_history.ReplayIds = None,
) -> SpreadsheetHistoryResult | SpreadsheetResult:
    replay = (
        change_history.Replay(session, found.principal.user_id, replay_ids)
        if (payload.remember or payload.undo_tokens)
        else None
    )
    result = await spreadsheet.apply(session, found, payload, replay=replay)
    if replay is not None and replay.tokens:
        await replay.save()
    await session.commit()
    return result


@router.post("/databases/{database_id}/rows/moves")
async def list_status_moves(
    payload: DatabaseMovesQuery,
    found: LiveDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseMoves:
    """Where the caller may take the statuses with rules, in up to 500 rows: for a board, which
    offers only the columns a card can go to and a new one can start in. Rows the caller cannot
    read are left out."""
    schema = Schema(found.database.properties)
    readable = await session.scalars(
        select(Page.id).where(
            Page.id.in_(payload.row_ids),
            Page.parent_id == found.id,
            Page.kind == PageKind.ROW,
            Reader(principal).rows_visible(found.id),
        )
    )
    return DatabaseMoves(
        start=await rows.start_moves(session, principal, found.access, schema),
        rows=await rows.row_moves(
            session,
            principal,
            found.access,
            schema,
            list(readable),
            project_id=found.page.project_id,
        ),
    )


@router.post("/databases/{database_id}/rows/bulk-update", response_model_exclude_none=True)
async def bulk_update_database_rows(
    payload: DatabaseBulkUpdate,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseBulkOutcome:
    """Set the same values on up to 500 rows. Answers 404 unless the caller can read all."""
    changed = await rows.bulk_update(session, principal, found, payload.row_ids, payload.values)
    await session.commit()
    return DatabaseBulkOutcome(row_ids=changed)


@router.post("/databases/{database_id}/rows/merge", response_model_exclude_none=True)
async def merge_database_rows(
    payload: DatabaseMerge,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseBulkOutcome:
    """Merge duplicates into the row kept: values, links and text. The others are trashed."""
    others = [row_id for row_id in payload.row_ids if row_id != payload.keep_id]
    for row_id in others:
        await rooms.flush(row_id)
    trashed = await merging.merge_rows(session, principal, found, payload.keep_id, others)
    blocks = await merging.body_blocks(session, payload.keep_id, others)
    await session.commit()
    rooms.recheck(trashed)
    if blocks:
        await _append_blocks(session, principal, payload.keep_id, blocks)
    return DatabaseBulkOutcome(row_ids=trashed)


async def _append_blocks(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID, blocks: list[document.Json]
) -> None:
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)

    async def insert(locked: AsyncSession, draft: Any) -> None:
        await permissions.lock_membership(locked, principal, found.page.workspace_id)
        await pages.lock_for_content(locked, found)
        document.append_content(draft, page_content(blocks))

    try:
        await rooms.write(page_id, None, editor_id=found.access.user_id, draft_change=insert)
    except DocumentTooLarge as exc:
        raise ApiError(413, "page.too_large", f"The page would be too large: {exc}") from exc


@router.post("/databases/{database_id}/rows/bulk-trash", response_model_exclude_none=True)
async def bulk_trash_database_rows(
    payload: DatabaseBulkTrash,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    replay_ids: change_history.ReplayIds = None,
) -> DatabaseBulkTrashOutcome:
    """Move up to 500 rows to the trash. Answers 404 unless the caller can read all."""
    replay = (
        change_history.Replay(session, principal.user_id, replay_ids)
        if (payload.remember or payload.undo_tokens is not None)
        else None
    )
    trashed, timestamps = await rows.bulk_trash(
        session,
        principal,
        found,
        payload.row_ids,
        undo_tokens=payload.undo_tokens,
        replay=replay,
    )
    if replay is not None:
        await replay.save()
    await session.commit()
    rooms.recheck(trashed)
    return DatabaseBulkTrashOutcome(
        row_ids=trashed,
        trashed_at=timestamps,
        undo_tokens=replay.tokens if replay else None,
        undo_replay=replay.id if replay and replay.replayed else None,
    )


@router.post("/databases/{database_id}/rows/bulk-restore", response_model_exclude_none=True)
async def bulk_restore_database_rows(
    payload: DatabaseBulkRestore,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    replay_ids: change_history.ReplayIds = None,
) -> DatabaseBulkOutcome:
    """Take up to 500 rows out of the trash. Answers 404 unless the caller can read all."""
    replay = (
        change_history.Replay(session, principal.user_id, replay_ids)
        if payload.undo_tokens is not None
        else None
    )
    restored = await rows.bulk_restore(
        session,
        principal,
        found,
        payload.row_ids,
        expected_trashed_at=payload.expected_trashed_at,
        undo_tokens=payload.undo_tokens,
        replay=replay,
    )
    if replay is not None:
        await replay.save()
    await session.commit()
    return DatabaseBulkOutcome(
        row_ids=restored,
        undo_tokens=replay.tokens if replay else None,
        undo_replay=replay.id if replay and replay.replayed else None,
    )


# --- Templates --------------------------------------------------------------


async def _template_and_database(
    template_id: uuid.UUID, principal: Principal, session: SessionDep
) -> tuple[DatabaseTemplate, DatabaseAccess]:
    template = await session.get(DatabaseTemplate, template_id)
    if template is None:
        raise not_found("Template")
    found = await _owning_database(
        session, principal, template.database_id, Role.EDITOR, "Template"
    )
    return template, found


@router.get("/databases/{database_id}/linkable-pages")
async def list_linkable_pages(
    found: ReadableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[str, Query(max_length=200, description="Part of a title.")] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 30,
    ids: Annotated[
        list[uuid.UUID] | None,
        Query(
            max_length=50,
            description="Only these pages, the ones among them it can point at (q is ignored).",
        ),
    ] = None,
) -> list[DatabaseLinkablePage]:
    """Standalone pages of the project that a page property can point at, among the ones the
    caller can read: titles containing the text, those starting with it first; or the ones
    among ``ids``, to show a choice made earlier."""
    return [
        DatabaseLinkablePage.model_validate(page, from_attributes=True)
        for page in await rows.linkable_pages(session, principal, found, q, limit, ids=ids)
    ]


@router.get("/databases/{database_id}/templates")
async def list_database_templates(
    found: ReadableDatabase, principal: PrincipalDep, session: SessionDep
) -> list[DatabaseTemplateOut]:
    return [
        await _template(session, principal, found, template)
        for template in await rows.list_templates(session, found.id)
    ]


@router.post("/databases/{database_id}/templates", status_code=status.HTTP_201_CREATED)
async def create_database_template(
    payload: DatabaseTemplateCreate,
    found: EditableDatabase,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseTemplateOut:
    template = await rows.save_template(session, principal, found, None, payload.model_dump())
    await session.commit()
    return await _template(session, principal, found, template)


@router.post("/database-rows/{row_id}/template", status_code=status.HTTP_201_CREATED)
async def save_row_as_template(
    payload: DatabaseTemplateFromRow,
    found: EditableRow,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseTemplateOut:
    """Make a template whose new rows start with a copy of the page of this row, its blocks
    and embedded views included. The title and values of the row are not kept."""
    await rooms.flush(found.id)
    database = await get_database(session, principal, found.database_id, Role.EDITOR)
    template = await rows.save_row_as_template(
        session, principal, found, database, name=payload.name, template_id=payload.template_id
    )
    await session.commit()
    await session.refresh(template)
    return await _template(session, principal, database, template)


@router.patch("/database-templates/{template_id}")
async def update_database_template(
    template_id: uuid.UUID,
    payload: DatabaseTemplateUpdate,
    principal: PrincipalDep,
    session: SessionDep,
) -> DatabaseTemplateOut:
    template, found = await _template_and_database(template_id, principal, session)
    await rows.save_template(
        session, principal, found, template, payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    await session.refresh(template)
    return await _template(session, principal, found, template)


@router.delete("/database-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_database_template(
    template_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    template, found = await _template_and_database(template_id, principal, session)
    await rows.delete_template(session, found, template)
    await session.commit()


# --- CSV --------------------------------------------------------------------


@router.get(
    "/databases/{database_id}/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
async def export_database_csv(
    found: LiveDatabase,
    principal: PrincipalDep,
    session: SessionDep,
    view_id: uuid.UUID | None = None,
) -> Response:
    """The rows the caller can read as CSV, filtered and ordered like the view if one is given."""
    content = await csvio.export_csv(session, principal, found, view_id=view_id)
    await session.commit()
    name = "".join(c for c in found.page.title if c.isalnum() or c in " -_").strip() or "database"
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


@router.post("/databases/{database_id}/import")
async def import_database_csv(
    payload: DatabaseImport, found: EditableDatabase, principal: PrincipalDep, session: SessionDep
) -> DatabaseImportOutcome:
    """Create rows from a CSV with a header row; ``dry_run`` (the default) only reports."""
    outcome = await csvio.import_csv(
        session,
        principal,
        found,
        csv_text=payload.csv,
        mapping=payload.mapping,
        create_missing=payload.create_missing,
        people={name: str(user_id) for name, user_id in payload.people.items()},
        dry_run=payload.dry_run,
    )
    await session.commit()
    return DatabaseImportOutcome(
        applied=outcome.applied,
        rows=outcome.rows,
        columns=[column.__dict__ for column in outcome.columns],
        created=len(outcome.created),
    )
