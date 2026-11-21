"""Personal assignments shared by My tasks, Home, Inbox and MCP."""

import uuid
from datetime import date, datetime

from pydantic import BaseModel
from sqlalchemy import CTE, Date, DateTime, and_, case, cast, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from syna import permissions
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.feed_pagination import FeedCursor, feed_page
from syna.pages.models import Page
from syna.permissions import Principal
from syna.workspaces.models import Project, Role


class HomePageItem(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_slug: str
    project_name: str
    title: str
    updated_at: datetime


class HomeAssignedRow(HomePageItem):
    database_title: str
    due: str | None
    version: int
    status_property: str | None
    previous_status: str | bool | None
    complete_status: str | bool | None
    schema_version: int


class AssignedTask(HomeAssignedRow):
    database_id: uuid.UUID
    project_id: uuid.UUID
    status_name: str | None


class TaskFeed(BaseModel):
    tasks: list[AssignedTask]
    next_cursor: str | None
    revision: str


class TaskCursor(FeedCursor):
    due_day: date | None
    title: str
    id: uuid.UUID


def _first_property(kind: PropertyType):
    return func.jsonb_path_query_first(
        Database.properties,
        cast(
            f'$[*] ? (@.type == "{kind.value}" && (!exists(@.deleted_at) || @.deleted_at == null))',
            JSONPATH,
        ),
        type_=JSONB,
    )


class TaskFacet(BaseModel):
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    database_id: uuid.UUID
    database_title: str
    status_name: str | None
    bucket: str
    count: int


def _due_day(zone: str):
    due = DatabaseRow.values[_first_property(PropertyType.DATE)["id"].astext]["start"].astext
    return case(
        (func.length(due) == 10, due.cast(Date)),
        else_=func.timezone(zone, due.cast(DateTime(timezone=True))).cast(Date),
    )


def _status_name():
    # A configured status supersedes the first live status; a checkbox does not.
    props = (
        func.jsonb_array_elements(Database.properties)
        .table_valued("value", with_ordinality="position")
        .render_derived()
    )
    prop = props.c.value.cast(JSONB)
    status = (
        select(prop)
        .select_from(props)
        .where(prop["type"].astext == "status", prop["deleted_at"].astext.is_(None))
        .order_by(
            (prop["id"].astext == Database.task_settings["done_property"].astext)
            .desc()
            .nulls_last(),
            props.c.position,
        )
        .limit(1)
        .correlate(Database)
        .scalar_subquery()
    )
    options = func.jsonb_array_elements(status["config"]["options"]).table_valued("value")
    option = options.c.value.cast(JSONB)
    return (
        select(option["name"].astext)
        .select_from(options)
        .where(option["id"].astext == DatabaseRow.values[status["id"].astext].astext)
        .correlate(DatabaseRow, Database)
        .scalar_subquery()
    )


def assigned_query(
    principal: Principal, scope: CTE, *, due_by: date | None = None, zone: str = "UTC", parent=None
):
    """Open assignments under current access, before pagination or badge aggregation."""
    parent = parent if parent is not None else aliased(Page)
    # Match the caller only in live person properties, never in a relation, text or deleted field.
    prop = func.jsonb_array_elements(Database.properties).table_valued("value")
    definition = prop.c.value.cast(JSONB)
    assigned = (
        select(1)
        .select_from(prop)
        .where(
            definition["type"].astext == "person",
            definition["deleted_at"].astext.is_(None),
            or_(
                Database.task_settings["assigned_property"].astext.is_(None),
                definition["id"].astext == Database.task_settings["assigned_property"].astext,
            ),
            DatabaseRow.values[definition["id"].astext].contains([str(principal.user_id)]),
        )
        .correlate(Database, DatabaseRow)
        .exists()
    )
    configured = Database.task_settings["done_property"].astext
    done_id = func.coalesce(configured, _first_property(PropertyType.STATUS)["id"].astext)
    option = (
        func.jsonb_array_elements(definition["config"]["options"])
        .table_valued("value")
        .alias("choice")
    )
    choice = option.c.value.cast(JSONB)
    selected = DatabaseRow.values[definition["id"].astext]
    status_complete = (
        select(1)
        .select_from(option)
        .where(
            choice["id"].astext == selected.astext,
            or_(
                and_(configured.is_(None), choice["group"].astext == "complete"),
                choice["id"].astext == Database.task_settings["done_option"].astext,
            ),
        )
        .correlate(prop, Database, DatabaseRow)
        .exists()
    )
    completed = (
        select(1)
        .select_from(prop)
        .where(
            definition["id"].astext == done_id,
            definition["deleted_at"].astext.is_(None),
            or_(
                and_(
                    definition["type"].astext == "checkbox",
                    Database.task_settings["done_option"].astext.is_(None),
                    selected == func.to_jsonb(True),
                ),
                and_(definition["type"].astext == "status", status_complete),
            ),
        )
        .correlate(Database, DatabaseRow)
        .exists()
    )
    stmt = (
        select(Page, Project, parent, Database, DatabaseRow, scope.c.role)
        .join_from(
            Page,
            scope,
            permissions.content_visible(principal, scope, Page.project_id, Page.level_rank),
        )
        .join(Project, Project.id == Page.project_id)
        .join(parent, parent.id == Page.parent_id)
        .join(Database, Database.id == parent.id)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(
            permissions.content_visible(principal, scope, parent.project_id, parent.level_rank),
            parent.trashed_at.is_(None),
            Page.trashed_at.is_(None),
            assigned,
            ~completed,
        )
        .options(
            load_only(
                Page.title,
                Page.project_id,
                Page.workspace_id,
                Page.level_rank,
                Page.trashed_at,
                Page.updated_at,
            ),
            load_only(
                parent.title,
                parent.project_id,
                parent.workspace_id,
                parent.level_rank,
                parent.trashed_at,
            ),
        )
        .order_by(Page.updated_at.desc(), Page.id)
    )
    if due_by is not None:
        stmt = stmt.where(_due_day(zone) <= due_by)
    return stmt


async def task_facets(
    session: AsyncSession, principal: Principal, scope: CTE, zone: str
) -> list[TaskFacet]:
    """Count the entire readable result by the dimensions shown in My tasks."""
    parent = aliased(Page)
    day = _due_day(zone)
    today = func.timezone(zone, func.now()).cast(Date)
    bucket = case(
        (day.is_(None), "undated"),
        (day < today, "overdue"),
        (day == today, "today"),
        (day <= today + 7, "week"),
        else_="later",
    )
    matches = (
        assigned_query(principal, scope, parent=parent)
        .order_by(None)
        .with_only_columns(
            Page.workspace_id,
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Database.id.label("database_id"),
            parent.title.label("database_title"),
            _status_name().label("status_name"),
            bucket.label("bucket"),
        )
        .subquery()
    )
    stmt = select(matches, func.count().label("count")).group_by(*matches.c)
    return [TaskFacet(**row) for row in (await session.execute(stmt)).mappings()]


def _filter_tasks(stmt, database_id, status_name):
    if database_id is not None:
        stmt = stmt.where(Database.id == database_id)
    if status_name is not None:
        stmt = stmt.where(_status_name() == status_name)
    return stmt


async def task_feed(
    session: AsyncSession,
    principal: Principal,
    scope: CTE,
    *,
    database_id: uuid.UUID | None,
    status_name: str | None,
    zone: str,
    limit: int,
    cursor: TaskCursor | None,
) -> TaskFeed:
    parent = aliased(Page)
    stmt = _filter_tasks(assigned_query(principal, scope, parent=parent), database_id, status_name)
    entries = (
        stmt.order_by(None)
        .with_only_columns(
            Page.id,
            Page.title,
            Page.updated_at,
            _due_day(zone).label("due_day"),
            parent.id.label("database_id"),
            parent.title.label("database_title"),
            Project.id.label("project_id"),
            Project.slug.label("project_slug"),
            Project.name.label("project_name"),
            DatabaseRow.version,
            Database.schema_version,
            scope.c.role,
        )
        .cte()
    )
    after = None
    if cursor is not None:
        tail = tuple_(entries.c.title, entries.c.id) > (cursor.title, cursor.id)
        day = entries.c.due_day
        if cursor.due_day is None:
            after = and_(day.is_(None), tail)
        else:
            after = or_(day > cursor.due_day, day.is_(None), and_(day == cursor.due_day, tail))

    rows, revision = await feed_page(
        session,
        entries,
        lambda c: (c.due_day.asc().nulls_last(), c.title, c.id),
        limit=limit,
        after=after,
    )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = TaskCursor(due_day=last.due_day, title=last.title, id=last.id).encode()
    ids = [row.id for row in rows[:limit]]
    tasks = (
        await assigned_rows(
            session,
            principal,
            scope,
            ids=ids,
            database_id=database_id,
            status_name=status_name,
            zone=zone,
            order_by_due=True,
        )
        if ids
        else []
    )
    return TaskFeed(tasks=tasks, next_cursor=next_cursor, revision=revision)


async def assigned_rows(
    session: AsyncSession,
    principal: Principal,
    scope: CTE,
    *,
    database_id: uuid.UUID | None = None,
    status_name: str | None = None,
    order_by_due: bool = False,
    ids: list[uuid.UUID] | None = None,
    limit: int | None = None,
    offset: int = 0,
    due_by: date | None = None,
    zone: str = "UTC",
) -> list[AssignedTask]:
    stmt = assigned_query(principal, scope, due_by=due_by, zone=zone).limit(limit).offset(offset)
    if ids is not None:
        stmt = stmt.where(Page.id.in_(ids))
    stmt = _filter_tasks(stmt, database_id, status_name)
    if order_by_due:
        stmt = stmt.order_by(None).order_by(_due_day(zone).asc().nulls_last(), Page.title, Page.id)
    schemas = {}
    items = []
    for page, project, parent_page, database, row, role in await session.execute(stmt):
        if database.id not in schemas:
            schemas[database.id] = Schema(database.properties)
        schema = schemas[database.id]
        active = schema.active
        date = next((p for p in active if p.type == PropertyType.DATE), None)
        due = (row.values.get(date.id) or {}).get("start") if date else None
        status = next((p for p in active if p.type == PropertyType.STATUS), None)
        settings = database.task_settings
        done = schema.get(settings["done_property"]) if "done_property" in settings else status
        complete: list[str | bool] = []
        if done and done.type is PropertyType.STATUS:
            status = done
            if "done_property" in settings:
                option = done.option(settings.get("done_option"))
                complete = [option["id"]] if option else []
            else:
                complete = [o["id"] for o in done.options if o.get("group") == "complete"]
        elif done and done.type is PropertyType.CHECKBOX and not settings.get("done_option"):
            complete = [True]
        previous = row.values.get(done.id) if done and complete else None
        option = status.option(row.values.get(status.id)) if status else None
        items.append(
            AssignedTask(
                id=page.id,
                workspace_id=page.workspace_id,
                project_id=project.id,
                project_slug=project.slug,
                project_name=project.name,
                title=page.title,
                updated_at=page.updated_at,
                database_id=parent_page.id,
                database_title=parent_page.title,
                status_name=option["name"] if option else None,
                due=due,
                version=row.version,
                schema_version=database.schema_version,
                status_property=done.id if done and complete else None,
                previous_status=previous,
                complete_status=complete[0]
                if complete and role.at_least(Role.EDITOR) and not principal.read_only
                else None,
            )
        )
    return items
