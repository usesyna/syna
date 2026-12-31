"""Personal assignments shared by My tasks, Home, Inbox and MCP."""

import re
import uuid
from datetime import UTC, date, datetime

from pydantic import BaseModel, Field
from sqlalchemy import (
    ARRAY,
    CTE,
    Date,
    DateTime,
    Uuid,
    and_,
    any_,
    case,
    cast,
    func,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from syna import permissions
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.databases.status_rules import rules_of
from syna.feed_pagination import FeedCursor, feed_page
from syna.pages.models import Page
from syna.permissions import Principal
from syna.workspaces.models import Project, Role


class HomePageItem(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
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


class TaskStatusOption(BaseModel):
    id: str
    name: str
    color: str
    completes_task: bool


class TaskStatus(BaseModel):
    property_id: str
    value: str | None
    options: list[TaskStatusOption]
    editable: bool
    ruled: bool = Field(
        description="Whether this status has rules: it then goes only where one of its own moves "
        "leads (`POST /databases/{database_id}/rows/moves`), also when none is listed. Without "
        "rules it goes anywhere, whatever the other statuses of the database do."
    )


class AssignedTask(HomeAssignedRow):
    database_id: uuid.UUID
    status_name: str | None
    status: TaskStatus | None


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


_ISO_DAY = r"\d{4}-\d{2}-\d{2}"
_DATE = rf"^{_ISO_DAY}$"
_MINUTES_SECONDS = r"(:[0-5]\d(:[0-5]\d)?|[0-5]\d([0-5]\d)?)"
# PostgreSQL also accepts 24:00 and leap seconds, which datetime cannot represent.
_TIMESTAMP = (
    rf"^{_ISO_DAY}T([01]\d|2[0-3]){_MINUTES_SECONDS}?([.]\d+)?"
    rf"(Z|[+-]\d{{2}}{_MINUTES_SECONDS}?([.]\d+)?)?$"
)


def assignment_date():
    props = (
        func.jsonb_array_elements(Database.properties)
        .table_valued("value", with_ordinality="position")
        .render_derived()
    )
    prop = props.c.value.cast(JSONB)
    value = DatabaseRow.values[prop["id"].astext]
    start = value["start"].astext
    instant = case(
        (
            and_(start.regexp_match(_TIMESTAMP), func.pg_input_is_valid(start, "timestamptz")),
            start.cast(DateTime(timezone=True)),
        ),
    )
    return (
        select(value)
        .select_from(props)
        .where(
            prop["type"].astext == PropertyType.DATE,
            prop["deleted_at"].astext.is_(None),
            or_(
                and_(start.regexp_match(_DATE), func.pg_input_is_valid(start, "date")),
                # An offset can move a valid local date outside the representable UTC range.
                instant.between(datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC)),
            ),
        )
        .order_by(props.c.position)
        .limit(1)
        .correlate(Database, DatabaseRow)
        .scalar_subquery()
    )


def parse_assignment_date(value: object) -> date | datetime | None:
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(_DATE, value):
            return date.fromisoformat(value)
        if re.match(rf"^{_ISO_DAY}T", value):
            return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        return None
    return None


def _due_day(zone: str):
    due = assignment_date()["start"].astext
    return case(
        (due.regexp_match(_DATE), due.cast(Date)),
        else_=func.timezone(zone, due.cast(DateTime(timezone=True))).cast(Date),
    )


_COMPLETION_NAMES = (
    "fatto",
    "fatta",
    "done",
    "completed",
    "completato",
    "completata",
    "complete",
    "chiuso",
    "chiusa",
    "closed",
    "risolto",
    "resolved",
    "fixed",
    "verified",
)


def _option_array(prop, path, variables=None):
    args = [prop["config"]["options"], cast(path, JSONPATH)]
    if variables is not None:
        args.append(variables)
    return func.jsonb_path_query_array(*args, type_=JSONB)


def _select_completion(prop, suffix=""):
    names = "|".join(_COMPLETION_NAMES)
    return _option_array(prop, f'$[*] ? (@.name like_regex "^({names})$" flag "i"){suffix}')


def _resolve_completion_property():
    configured = Database.task_settings["done_property"].astext
    props = (
        func.jsonb_array_elements(Database.properties)
        .table_valued("value", with_ordinality="position")
        .render_derived()
    )
    prop = props.c.value.cast(JSONB)
    kind = prop["type"].astext
    return (
        select(prop.label("definition"))
        .select_from(props)
        .where(
            prop["deleted_at"].astext.is_(None),
            or_(
                and_(
                    prop["id"].astext == configured,
                    kind.in_((PropertyType.STATUS, PropertyType.SELECT, PropertyType.CHECKBOX)),
                ),
                and_(
                    configured.is_(None),
                    or_(
                        kind == PropertyType.STATUS,
                        and_(
                            kind == PropertyType.SELECT,
                            func.jsonb_array_length(_select_completion(prop)) == 1,
                        ),
                    ),
                ),
            ),
        )
        .order_by((kind == PropertyType.STATUS).desc(), props.c.position)
        .limit(1)
        .correlate(Database)
        .lateral("task_completion_property")
    )


_completion_property = _resolve_completion_property()
_done_definition = _completion_property.c.definition
_done_id = _done_definition["id"].astext


def _completion_values():
    kind = _done_definition["type"].astext
    configured = Database.task_settings["done_property"].astext
    option = Database.task_settings["done_option"].astext
    return case(
        (
            and_(kind == PropertyType.CHECKBOX, option.is_(None)),
            func.jsonb_build_array(True, type_=JSONB),
        ),
        (kind == PropertyType.CHECKBOX, None),
        (
            configured.is_not(None),
            _option_array(
                _done_definition,
                "$[*] ? (@.id == $id).id",
                func.jsonb_build_object("id", option),
            ),
        ),
        (
            kind == PropertyType.STATUS,
            _option_array(
                _done_definition,
                '$[*] ? (@.group == "complete").id',
            ),
        ),
        (kind == PropertyType.SELECT, _select_completion(_done_definition, ".id")),
    )


def _status_definition():
    # A checkbox controls completion independently of the displayed status.
    return case(
        (
            _done_definition["type"].astext.in_((PropertyType.STATUS, PropertyType.SELECT)),
            _done_definition,
        ),
        else_=_first_property(PropertyType.STATUS),
    )


def assignment_status_name():
    status = _status_definition()
    options = func.jsonb_array_elements(
        func.jsonb_extract_path(status, "config", "options")
    ).table_valued("value")
    option = options.c.value.cast(JSONB)
    return (
        select(option["name"].astext)
        .select_from(options)
        .where(option["id"].astext == DatabaseRow.values[status["id"].astext].astext)
        .correlate(DatabaseRow, Database, _completion_property)
        .scalar_subquery()
    )


def assigned_query(
    principal: Principal,
    scope: CTE,
    *,
    due_by: date | None = None,
    due_from: date | None = None,
    zone: str = "UTC",
    parent=None,
):
    """Open assignments under current access, before pagination or badge aggregation."""
    parent = parent if parent is not None else aliased(Page)
    # Match the caller only in live person properties, never in a relation, text or deleted field.
    # From the properties to the rows, which the index on the values finds: listed first, and
    # as an array, or PostgreSQL may ask it about every row of the workspace instead.
    holder, held = aliased(Database), aliased(DatabaseRow)
    prop = func.jsonb_array_elements(holder.properties).table_valued("value")
    definition = prop.c.value.cast(JSONB)
    mine = func.jsonb_build_object(
        definition["id"].astext, func.jsonb_build_array(str(principal.user_id)), type_=JSONB
    )
    listed = (
        select(held.id)
        .select_from(holder)
        .join(prop, true())
        .join(held, and_(held.database_id == holder.id, held.values.contains(mine)))
        .where(
            definition["type"].astext == "person",
            definition["deleted_at"].astext.is_(None),
            or_(
                holder.task_settings["assigned_property"].astext.is_(None),
                definition["id"].astext == holder.task_settings["assigned_property"].astext,
            ),
        )
    )
    assigned = Page.id == any_(func.array(listed.scalar_subquery(), type_=ARRAY(Uuid)))
    completed = _completion_values().contains(func.jsonb_build_array(DatabaseRow.values[_done_id]))
    stmt = (
        select(Page, Project, parent, Database, DatabaseRow, scope.c.role)
        .join_from(
            Page,
            scope,
            permissions.content_visible(
                principal, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
            ),
        )
        .join(Project, Project.id == Page.project_id)
        .join(parent, parent.id == Page.parent_id)
        .join(Database, Database.id == parent.id)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .outerjoin(_completion_property, true())
        .where(
            permissions.content_visible(
                principal,
                scope,
                parent.project_id,
                parent.level_rank,
                audience_id=parent.audience_id,
            ),
            parent.trashed_at.is_(None),
            Page.trashed_at.is_(None),
            assigned,
            ~func.coalesce(completed, False),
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
    if due_from is not None:
        stmt = stmt.where(_due_day(zone) >= due_from)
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
            assignment_status_name().label("status_name"),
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
        stmt = stmt.where(assignment_status_name() == status_name)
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
    stmt = stmt.add_columns(
        _done_id,
        _completion_values(),
        _status_definition()["id"].astext,
        assignment_date()["start"].astext,
    )
    schemas = {}
    items = []
    for (
        page,
        project,
        parent_page,
        database,
        row,
        role,
        done_id,
        complete,
        status_id,
        due,
    ) in await session.execute(stmt):
        if database.id not in schemas:
            schemas[database.id] = Schema(database.properties)
        schema = schemas[database.id]
        status = schema.get(status_id) if status_id else None
        option = status.option(row.values.get(status.id)) if status else None
        editable = role.at_least(Role.EDITOR) and not principal.read_only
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
                status=TaskStatus(
                    property_id=status.id,
                    value=option["id"] if option else None,
                    options=[
                        TaskStatusOption(
                            id=o["id"],
                            name=o["name"],
                            color=o.get("color", "default"),
                            completes_task=status.id == done_id and o["id"] in (complete or []),
                        )
                        for o in status.options
                    ],
                    editable=editable,
                    ruled=bool(rules_of(status)),
                )
                if status
                else None,
                due=due,
                version=row.version,
                schema_version=database.schema_version,
                status_property=done_id if complete else None,
                previous_status=row.values.get(done_id) if complete else None,
                complete_status=complete[0] if complete and editable else None,
            )
        )
    return items
