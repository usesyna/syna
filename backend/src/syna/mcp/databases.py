"""The database tools of the MCP server: find, read, query and change databases.

Every tool calls the services the REST API calls (``syna.databases``), with the
token's principal, so it does exactly what the API lets the same token do:
reading needs the database page, changing rows, properties or views and
importing need a read-write token and the editor role in the database's project.
A database, row or view out of reach is answered exactly like one that does not
exist. Nothing here changes who can read something: no level is lowered, nothing
is moved, shared or published.

Agents read names and write ids: results key values by property id with the
property's name next to them; arguments take a property by its id or by its
name (names are unique in a database, case aside) and an option by its id or
name. Results that list rows or groups are bounded and paged.
"""

import uuid
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints

from syna import permissions
from syna.databases import calculations, service, views
from syna.databases.access import DatabaseAccess, get_database, load_database
from syna.databases.access import get_row as get_row_access
from syna.databases.models import DatabaseView
from syna.databases.properties import OPTION_TYPES, Property, PropertyType, Schema
from syna.databases.query import MAX_FILTER_DEPTH, MAX_SORTS, QuerySpec, query
from syna.databases.rows import read_row
from syna.mcp import content
from syna.mcp.tools import Arguments, Call, Id, Names, Outcome, _lines, tool
from syna.permissions import Role

type Json = dict[str, Any]

T = PropertyType
# Rows a query returns at once, groups a result lists.
MAX_ROWS = 100
MAX_GROUPS = 100
MAX_DATABASES = 200
# A value in a list of rows is shortened past these: get_row reads it whole.
CLIP_TEXT = 1_000
CLIP_ITEMS = 50

PropertyRef = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    Field(description="A property of the database: its id, or its name."),
]

FILTER_HELP = (
    'A condition {"property": <id or name>, "operator": ..., "value": ...}, or {"and": [...]} '
    'or {"or": [...]} of conditions (3 levels, 50 conditions). Operators: text: equals, '
    "does_not_equal, contains, does_not_contain, starts_with, ends_with; number: equals, "
    "greater_than, less_than, greater_than_or_equal_to, less_than_or_equal_to; select and "
    "status: equals, does_not_equal, is_any_of, is_none_of (option names or ids); "
    "multi_select, person (user id or 'me'), relation (row id): contains, does_not_contain; "
    "date: equals, before, after, on_or_before, on_or_after, between and overlaps (two "
    "dates), with YYYY-MM-DD or today, tomorrow, yesterday, one_week_ago, one_week_from_now, "
    "one_month_ago, one_month_from_now; checkbox: equals true or false; every type: "
    "is_empty, is_not_empty (no value)."
)


# --- Names and ids ----------------------------------------------------------


def _property_id(schema: Schema, key: Any) -> Any:
    """The id of the property ``key`` names, by id or by name (case aside); else ``key``,
    which the service then refuses as an unknown property."""
    if not isinstance(key, str) or schema.get(key) is not None:
        return key
    prop = schema.by_name_folded(key)
    return prop.id if prop is not None else key


def _values(schema: Schema, values: Mapping[str, Any]) -> dict[str, Any]:
    return {_property_id(schema, key): value for key, value in values.items()}


def _filter(node: Any, schema: Schema, depth: int = 0) -> Any:
    """A filter tree with its properties named by id; the service checks the rest."""
    if depth > MAX_FILTER_DEPTH or not isinstance(node, Mapping):
        return node
    if "and" in node or "or" in node:
        return {
            key: [_filter(child, schema, depth + 1) for child in value]
            if isinstance(value, list)
            else value
            for key, value in node.items()
        }
    if "property" in node:
        return {**node, "property": _property_id(schema, node["property"])}
    return node


def _sorts(sorts: list["Sort"] | None, schema: Schema) -> list[Json] | None:
    if sorts is None:
        return None
    return [
        {"property": _property_id(schema, sort.property), "direction": sort.direction}
        for sort in sorts
    ]


def _option_names(schema: Schema) -> dict[str, str]:
    return {
        option["id"]: option["name"]
        for prop in schema.active
        if prop.type in OPTION_TYPES
        for option in prop.options
    }


# --- Results ----------------------------------------------------------------


def _text(value: Any) -> str:
    """A value as one line of text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(part for part in (_text(item) for item in value) if part)
    if isinstance(value, Mapping):
        if "error" in value:
            return str(value["error"])
        if "start" in value:
            end = f" → {value['end']}" if value.get("end") else ""
            return f"{value['start']}{end}"
        if "name" in value:
            return _text(value["name"] or value.get("id"))
        for key in ("title", "file_name", "value"):
            if key in value:
                return _text(value[key])
        return ""
    return " ".join(str(value).split())


def _clip(value: Any) -> tuple[Any, bool]:
    """The value with long texts and lists shortened, and whether anything was."""
    if isinstance(value, str):
        return (value[:CLIP_TEXT] + "…", True) if len(value) > CLIP_TEXT else (value, False)
    if isinstance(value, list):
        items = [_clip(item) for item in value[:CLIP_ITEMS]]
        return [item for item, _ in items], len(value) > CLIP_ITEMS or any(c for _, c in items)
    if isinstance(value, Mapping):
        entries = {key: _clip(item) for key, item in value.items()}
        return {key: item for key, (item, _) in entries.items()}, any(
            c for _, c in entries.values()
        )
    return value, False


def _cell(prop: Property, cell: Any, users: Mapping[str, str]) -> Any:
    """A cell as the API returns it, with options and people by name for an agent."""
    kind = prop.type
    if kind in (T.SELECT, T.STATUS):
        option = prop.option(cell) if isinstance(cell, str) else None
        return option["name"] if option else None
    if kind is T.MULTI_SELECT:
        return [o["name"] for o in (prop.option(item) for item in cell or []) if o is not None]
    if kind is T.PERSON:
        return [{"id": user, "name": users.get(user)} for user in cell or []]
    if kind in (T.CREATED_BY, T.LAST_EDITED_BY):
        return {"id": cell, "name": users.get(cell)} if cell else None
    if kind is T.RELATION:
        return [{"id": item["id"], "title": item["title"]} for item in cell or []]
    return cell


def _row(
    row: Json,
    schema: Schema,
    users: Mapping[str, str],
    names: Names,
    workspace_id: uuid.UUID,
    *,
    clip: bool = False,
) -> Json:
    """A row of the API for an agent: values keyed by property id, with the name and type."""
    values: Json = {}
    clipped = False
    for prop in schema.active:
        if prop.type is T.TITLE or prop.id not in row["values"]:
            continue
        value = _cell(prop, row["values"][prop.id], users)
        if clip:
            value, shortened = _clip(value)
            clipped = clipped or shortened
        values[prop.id] = {"name": prop.name, "type": prop.type, "value": value}
    out = {
        "id": row["id"],
        "uri": content.page_uri(row["id"]),
        "database_id": row["database_id"],
        "title": row["title"],
        "number": row["number"],
        "level": names.level(workspace_id, row["level_rank"]),
        "version": row["version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "in_trash": row["trashed_at"] is not None,
        "values": values,
        "untrusted": True,
    }
    if clipped:
        out["shortened"] = True
    return out


def _row_line(row: Json) -> str:
    cells = [
        f"{cell['name']}: {text}"
        for cell in row["values"].values()
        if (text := _text(cell["value"])) and not (cell["type"] is T.CHECKBOX and text == "No")
    ]
    line = (
        f"- {row['title'] or '(untitled)'} [{row['level']['name'] or row['level']['rank']}] "
        f"id={row['id']} version={row['version']}"
    )
    if row["in_trash"]:
        line += " (in the trash)"
    return line + (": " + "; ".join(cells) if cells else "")


def _property(prop: Property) -> Json:
    out: Json = {"id": prop.id, "name": prop.name, "type": prop.type, "config": prop.config}
    if prop.deleted_at is not None:
        out["deleted_at"] = prop.deleted_at
    return out


def _property_line(prop: Property) -> str:
    detail = ""
    if prop.type in OPTION_TYPES:
        detail = ": " + ", ".join(option["name"] for option in prop.options)
    elif prop.type is T.FORMULA:
        detail = f": {prop.config.get('expression', '')}"
    elif prop.type is T.RELATION:
        detail = f" to database {prop.config.get('database_id')}"
    elif prop.type is T.ROLLUP:
        detail = f": {prop.config.get('function')}"
    return f"- {prop.name} ({prop.type}{detail}) id={prop.id}"


def _view(view: DatabaseView) -> Json:
    return {
        "id": view.id,
        "name": view.name,
        "layout": view.layout,
        "position": view.position,
        "config": view.config,
    }


def _view_line(view: DatabaseView, schema: Schema) -> str:
    config = view.config or {}
    parts = [str(view.layout)]
    if config.get("group_by") and (prop := schema.get(config["group_by"])):
        parts.append(f"grouped by {prop.name}")
    if config.get("filter"):
        parts.append("filtered")
    if config.get("sorts"):
        parts.append("sorted")
    return f"- {view.name} [{', '.join(parts)}] id={view.id}"


def _groups(
    groups: list[Json] | None, schema: Schema, users: Mapping[str, str]
) -> tuple[list[Json] | None, bool]:
    """Groups with the name of their key, at most :data:`MAX_GROUPS` of them."""
    if groups is None:
        return None, False
    options = _option_names(schema)
    named = [
        {
            **group,
            "name": None
            if group["key"] is None
            else options.get(group["key"]) or users.get(group["key"]),
        }
        for group in groups[:MAX_GROUPS]
    ]
    return named, len(groups) > MAX_GROUPS


def _group_label(group: Json) -> str:
    return "(no value)" if group["key"] is None else group["name"] or group["key"]


async def _database(call: Call, found: DatabaseAccess) -> Outcome:
    """A database with its properties and views, as an agent reads it."""
    page = found.page
    schema = Schema(found.database.properties)
    names = await Names.load(call.session, [page.workspace_id], [page.project_id])
    saved = await views.list_views(call.session, page.id)
    level = names.level_name(page.workspace_id, page.level_rank)
    data = {
        "database": {
            "id": page.id,
            "uri": content.page_uri(page.id),
            "title": page.title,
            "description": found.database.description,
            **names.where(page.workspace_id, page.project_id),
            "parent_id": page.parent_id,
            "level": names.level(page.workspace_id, page.level_rank),
            "link": content.page_link(page.id),
            "schema_version": found.database.schema_version,
            "can_edit": found.access.role.at_least(Role.EDITOR) and not call.principal.read_only,
            "in_trash": page.trashed_at is not None,
            "untrusted": True,
        },
        "properties": [_property(prop) for prop in schema.active],
        "deleted_properties": [_property(prop) for prop in schema.all if prop.deleted_at],
        "views": [_view(view) for view in saved],
    }
    description = (found.database.description or "").strip()
    lines = [
        f"# {page.title or '(untitled)'}",
        f"[database, {names.place(page.workspace_id, page.project_id)}, {level}] "
        f"{content.page_uri(page.id)}" + (" (in the trash)" if page.trashed_at else ""),
        *([description] if description else []),
        "Properties:",
        *(_property_line(prop) for prop in schema.active),
        "Views (the first is the one the database opens with):",
        *(_view_line(view, schema) for view in saved),
    ]
    return Outcome(data, "\n".join(lines))


# --- Finding and reading ----------------------------------------------------


class ListDatabases(Arguments):
    workspace_id: Id | None = Field(default=None, description="Only this workspace.")
    project_id: Id | None = Field(default=None, description="Only this project.")
    limit: int = Field(default=100, ge=1, le=MAX_DATABASES)


@tool(
    "list_databases",
    ListDatabases,
    target="database",
    description=(
        "List the databases you can open, by title, wherever they sit in the page tree: in "
        "a project, a workspace or everywhere. Read one's properties and views with "
        "get_database and its rows with query_database."
    ),
)
async def list_databases(call: Call, args: ListDatabases) -> Outcome:
    if args.project_id is not None:
        access = await permissions.require_project_access(
            call.session, call.principal, args.project_id
        )
        workspace_ids = [access.workspace_id]
    elif args.workspace_id is not None:
        await permissions.require_workspace_access(call.session, call.principal, args.workspace_id)
        workspace_ids = [args.workspace_id]
    else:
        reached = await permissions.list_workspace_access(call.session, call.principal)
        workspace_ids = [access.workspace_id for access in reached]
    found = []
    for workspace_id in workspace_ids:
        found += [
            page
            for page in await service.list_databases(call.session, call.principal, workspace_id)
            if args.project_id is None or page.project_id == args.project_id
        ]
    more = len(found) > args.limit
    found = found[: args.limit]
    names = await Names.load(
        call.session, {page.workspace_id for page in found}, {page.project_id for page in found}
    )
    out = [
        {
            "id": page.id,
            "uri": content.page_uri(page.id),
            "title": page.title,
            **names.where(page.workspace_id, page.project_id),
            "parent_id": page.parent_id,
            "level": names.level(page.workspace_id, page.level_rank),
            "link": content.page_link(page.id),
            "untrusted": True,
        }
        for page in found
    ]
    lines = [
        f"- {page.title or '(untitled)'} [{names.place(page.workspace_id, page.project_id)}, "
        f"{names.level_name(page.workspace_id, page.level_rank)}] id={page.id}"
        for page in found
    ]
    if more:
        lines.append("(More databases: narrow to a project or a workspace.)")
    return Outcome(
        {"databases": out, "more": more},
        _lines("Databases you can open:", lines, "No database you can open here."),
    )


class GetDatabase(Arguments):
    database_id: Id


@tool(
    "get_database",
    GetDatabase,
    target="database",
    description=(
        "Read a database's structure: its description, its properties (id, name, type and "
        "configuration, such as the options of a select) and its saved views (layout, "
        "filter, sorts, grouping, visible properties, calculations). Its rows are read with "
        "query_database."
    ),
)
async def get_database_tool(call: Call, args: GetDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, in_trash=None)
    return await _database(call, found)


class Sort(Arguments):
    property: PropertyRef
    direction: Literal["ascending", "descending"] = "ascending"


class GroupKey(Arguments):
    key: str | None = Field(
        max_length=64,
        description="The key of a group as query_database lists it, or null for no value.",
    )


class QueryDatabase(Arguments):
    database_id: Id
    view_id: Id | None = Field(
        default=None, description="Run this saved view: its filter, sorts and grouping."
    )
    filter: dict[str, Any] | None = Field(
        default=None, description=FILTER_HELP + " Added to the view's filter (see filter_mode)."
    )
    filter_mode: Literal["and", "replace"] = Field(
        default="and",
        description="replace: use this filter instead of the view's (none when it is absent).",
    )
    sorts: list[Sort] | None = Field(
        default=None, max_length=MAX_SORTS, description="Replaces the view's sorts."
    )
    group_by: PropertyRef | None = Field(
        default=None,
        description="Group by a select, multi-select, status or person property instead of "
        "the view's grouping: the result lists the groups with their counts.",
    )
    group: GroupKey | None = Field(
        default=None, description="Only the rows of this group (the counts cover all groups)."
    )
    search: str | None = Field(default=None, max_length=200, description="Words of the title.")
    cursor: str | None = Field(
        default=None, max_length=4000, description="next_cursor of the previous call."
    )
    limit: int = Field(default=25, ge=1, le=MAX_ROWS)


@tool(
    "query_database",
    QueryDatabase,
    target="database",
    description=(
        "List the rows of a database you can read, with their values: by a saved view, or "
        "with your own filter, sorts, title search and grouping. Values are keyed by property "
        "id with the property's name, options and people by name; long values are shortened "
        "(read the row whole with get_row). total counts the matching rows you can read; "
        "pass next_cursor back as cursor for more."
    ),
)
async def query_database(call: Call, args: QueryDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    schema = Schema(found.database.properties)
    result = await query(
        call.session,
        call.principal,
        found,
        QuerySpec(
            view_id=args.view_id,
            filter=_filter(args.filter, schema),
            filter_mode=args.filter_mode,
            sorts=_sorts(args.sorts, schema),
            group_by=_property_id(schema, args.group_by) if args.group_by else None,
            group=args.group.model_dump() if args.group is not None else None,
            search=args.search,
            cursor=args.cursor,
            limit=args.limit,
        ),
    )
    workspace_id = found.page.workspace_id
    names = await Names.load(call.session, [workspace_id])
    found_rows = [
        _row(row, schema, result.users, names, workspace_id, clip=True) for row in result.rows
    ]
    groups, more_groups = _groups(result.groups, schema, result.users)
    lines = [_row_line(row) for row in found_rows]
    if any(row.get("shortened") for row in found_rows):
        lines.append("(Some values are shortened: read the row whole with get_row.)")
    if groups is not None:
        lines.append(
            "Groups: "
            + ", ".join(f"{_group_label(g)} ({g['count']}) key={g['key']}" for g in groups)
        )
    if result.next_cursor:
        lines.append(f"More rows: call query_database again with cursor={result.next_cursor}")
    header = f"{result.total} matching rows you can read; {len(found_rows)} here:"
    return Outcome(
        {
            "database_id": found.id,
            "rows": found_rows,
            "total": result.total,
            "next_cursor": result.next_cursor,
            "groups": groups,
            "more_groups": more_groups,
        },
        _lines(header, lines, "No row you can read matches."),
    )


class GetRow(Arguments):
    row_id: Id


@tool(
    "get_row",
    GetRow,
    target="database_row",
    description=(
        "Read one row of a database with all its values (relations, rollups and formulas as "
        "you may read them) and its version, which update_row takes as base_version. A row "
        "is also a page: get_page reads its body and update_page writes it."
    ),
)
async def get_row(call: Call, args: GetRow) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, in_trash=None)
    row, users = await read_row(call.session, call.principal, found)
    schema = Schema((await load_database(call.session, found.database_id)).properties)
    workspace_id = found.page.workspace_id
    names = await Names.load(call.session, [workspace_id], [found.page.project_id])
    out = _row(row, schema, users, names, workspace_id)
    lines = [
        f"# {out['title'] or '(untitled)'}",
        f"[row of database {out['database_id']}, "
        f"{names.place(workspace_id, found.page.project_id)}, "
        f"{names.level_name(workspace_id, found.page.level_rank)}, version {out['version']}] "
        f"{content.page_uri(found.id)}" + (" (in the trash)" if out["in_trash"] else ""),
        *(
            f"- {cell['name']} ({cell['type']}) id={property_id}: {_text(cell['value'])}"
            for property_id, cell in out["values"].items()
        ),
    ]
    return Outcome({"row": out}, "\n".join(lines))


class CalculateDatabase(Arguments):
    database_id: Id
    view_id: Id | None = Field(
        default=None, description="Calculate over this view's rows, with its calculations."
    )
    filter: dict[str, Any] | None = Field(default=None, description=FILTER_HELP)
    filter_mode: Literal["and", "replace"] = "and"
    search: str | None = Field(default=None, max_length=200, description="Words of the title.")
    group_by: PropertyRef | None = Field(
        default=None, description="Calculate per group of this property too."
    )
    calculations: dict[str, str] | None = Field(
        default=None,
        max_length=100,
        description=(
            "{property id or name: function} instead of the view's. Every property: count, "
            "count_values, count_unique, count_empty, percent_empty, percent_not_empty; "
            "numbers: sum, average, median, min, max, range; dates: earliest, latest, range "
            "(days)."
        ),
    )


@tool(
    "calculate_database",
    CalculateDatabase,
    target="database",
    description=(
        "Calculate over the rows of a database you can read (a view's, or those your filter "
        "matches): counts, sums, averages, earliest and latest dates, per group too. A "
        "calculation that would take too much has no value and the code too_large, never a "
        "partial number."
    ),
)
async def calculate_database(call: Call, args: CalculateDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    schema = Schema(found.database.properties)
    chosen = (
        {_property_id(schema, key): function for key, function in args.calculations.items()}
        if args.calculations is not None
        else None
    )
    result = await calculations.calculate(
        call.session,
        call.principal,
        found,
        QuerySpec(
            view_id=args.view_id,
            filter=_filter(args.filter, schema),
            filter_mode=args.filter_mode,
            search=args.search,
            group_by=_property_id(schema, args.group_by) if args.group_by else None,
        ),
        chosen,
    )

    def named(results: list[Json]) -> list[Json]:
        return [
            {**entry, "name": prop.name if (prop := schema.get(entry["property"])) else None}
            for entry in results
        ]

    def line(entry: Json) -> str:
        value = entry["error"] if entry.get("error") else entry["value"]
        return f"{entry['name']} {entry['function']}: {value}"

    results = named(result.results)
    groups, more_groups = _groups(result.groups, schema, {})
    for group in groups or []:
        group["results"] = named(group["results"])
    lines = [f"- {line(entry)}" for entry in results]
    for group in groups or []:
        lines.append(
            f"Group {_group_label(group)} ({group['count']} rows): "
            + "; ".join(line(entry) for entry in group["results"])
        )
    return Outcome(
        {
            "database_id": found.id,
            "total": result.total,
            "results": results,
            "groups": groups,
            "more_groups": more_groups,
        },
        _lines(
            f"Over {result.total} rows you can read:",
            lines,
            f"No calculation to make over {result.total} rows: give calculations.",
        ),
    )
