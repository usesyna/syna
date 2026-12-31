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

import contextlib
import re
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import AliasChoices, Field, StringConstraints
from pydantic_core import to_json
from sqlalchemy import Uuid, any_, func, literal, select, tuple_
from sqlalchemy.dialects.postgresql import ARRAY

from syna import permissions
from syna.databases import (
    ai_fill,
    calculations,
    carrying,
    csvio,
    forms,
    merging,
    places,
    presets,
    project_map,
    rows,
    service,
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
    load_database,
    not_found,
    readable_subpage,
)
from syna.databases.access import get_row as get_row_access
from syna.databases.assigned import assigned_rows
from syna.databases.compute import Computer, Used
from syna.databases.form_schemas import FormFieldSettings, FormSettings
from syna.databases.models import (
    Database,
    DatabaseRow,
    DatabaseView,
    DatabaseViewLayout,
)
from syna.databases.properties import (
    MAX_LIST,
    OPTION_TYPES,
    REFERENCE_TYPES,
    ROLLUP_FUNCTIONS,
    Property,
    PropertyType,
    Schema,
    check_config_keys,
    invalid,
)
from syna.databases.query import MAX_FILTER_DEPTH, MAX_SORTS, QuerySpec, query
from syna.databases.schemas import (
    ON_PAGE_HELP,
    PAGE_LAYOUT_HELP,
    ConversionMapping,
    DatabaseSourceOut,
    DatabaseStatusMove,
    OnPage,
    SyncedDatabaseCreate,
)
from syna.db import after_outer_commit
from syna.mcp import content
from syna.mcp.authorization import Refusal
from syna.mcp.organisation import pickable_members
from syna.mcp.tools import (
    PAGE_IDS,
    Arguments,
    AssistantActor,
    Call,
    Id,
    LevelRank,
    McpActor,
    Names,
    Outcome,
    ReplayIds,
    Title,
    ToolError,
    _audit_write,
    _lines,
    _new_state,
    depend_on,
    tool,
)
from syna.pages import dependencies, display
from syna.pages import service as pages
from syna.pages.markdown import take_inserted_answer
from syna.pages.models import Page, PageKind
from syna.pages.realtime import rooms
from syna.pages.template_catalog import Language
from syna.permissions import Role
from syna.storage.models import Attachment
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import Workspace

type Json = dict[str, Any]

T = PropertyType

# A property and its options: parts of the database the result names with them.
PROPERTY_IDS: ReplayIds = {
    "id": "part",
    "config": {
        "options": [{"id": "part"}],
        "default_option_id": "part",
        "rules": [{"id": "part"}],
    },
}
# A database as get_database returns it.
DATABASE_IDS: ReplayIds = {
    "database": PAGE_IDS,
    "properties": [PROPERTY_IDS],
    "views": [{"id": "part"}],
}
# Rows a query returns at once, groups a result lists.
MAX_ROWS = 100
MAX_GROUPS = 100
MAX_DATABASES = 200
# Rows created, trashed or restored in one call.
MAX_BATCH = 100
BODY_MAX_CHARS = 20_000
# A value in a list of rows is shortened past these: get_row reads it whole.
CLIP_TEXT = 1_000
CLIP_ITEMS = 50

PropertyName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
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
    "multi_select, person (user id or 'me'), relation (row id, or 'this_page' for the page the "
    "view is shown in), page (page id), mention (the id of a page, a "
    "row or a database, @ and a user id, '@me', or a day): contains, does_not_contain; "
    "date: equals, before, after, on_or_before, on_or_after, between and overlaps (two "
    "dates), with YYYY-MM-DD or today, tomorrow, yesterday, one_week_ago, one_week_from_now, "
    "one_month_ago, one_month_from_now, and is_within a period: this_week, last_week, "
    "next_week, the same with month and year, past_30_days, next_7_days (any number of days, "
    "today included); checkbox: equals true or false; every type: "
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


def _require_version_to_rename(
    schema: Schema, title: str | None, values: Mapping[str, Any], base_version: int | None
) -> None:
    """A rename, given as ``title`` or as the title property, is written over the title the
    row has: it needs the version read, so that a rename made since is not overwritten.
    Values alone are merged and need none."""
    renames = title is not None or any(
        (prop := schema.get(_property_id(schema, key))) is not None and prop.type is T.TITLE
        for key in values
    )
    if renames and base_version is None:
        raise ToolError(
            "request.invalid",
            "Renaming a row needs base_version: read the row again with get_row and pass its "
            "version, so that a rename made since is not overwritten",
        )


_LOCAL_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?")


def _in_zone(value: Any, zone: ZoneInfo) -> Any:
    """A date value with each time given without an offset read in ``zone``; the service
    checks the rest."""
    if isinstance(value, Mapping):
        return {
            key: _in_zone(part, zone) if key in ("start", "end") and isinstance(part, str) else part
            for key, part in value.items()
        }
    if not isinstance(value, str) or not _LOCAL_TIME.fullmatch(value.strip()):
        return value
    try:
        return datetime.fromisoformat(value.strip()).replace(tzinfo=zone).isoformat()
    except ValueError:
        return value


async def _workspace_zone(call: Call, workspace_id: uuid.UUID) -> ZoneInfo:
    workspace = await call.session.get(Workspace, workspace_id)
    return ZoneInfo(workspace_settings.get_settings(workspace).time_zone if workspace else "UTC")


async def _row_values(
    call: Call, schema: Schema, workspace_id: uuid.UUID, entries: Iterable[Mapping[str, Any]]
) -> list[Json]:
    values = [
        {_property_id(schema, key): value for key, value in entry.items()} for entry in entries
    ]
    by_name: dict[str, list[str]] | None = None
    member_ids: set[uuid.UUID] | None = None
    zone: ZoneInfo | None = None
    for entry in values:
        for key, value in entry.items():
            prop = schema.get(key)
            if prop is not None and prop.type is T.DATE and isinstance(value, str | Mapping):
                zone = zone or await _workspace_zone(call, workspace_id)
                entry[key] = _in_zone(value, zone)
                continue
            if (
                prop is None
                or prop.type is not T.PERSON
                or not isinstance(value, list)
                or len(value) > MAX_LIST
                or not all(isinstance(item, str) for item in value)
            ):
                continue
            resolved = []
            for item in value:
                if by_name is None:
                    by_name = {}
                    for member_id, name, _ in await pickable_members(
                        call.session, call.principal, workspace_id
                    ):
                        by_name.setdefault(name.strip().casefold(), []).append(str(member_id))
                try:
                    user_id = uuid.UUID(item)
                except ValueError:
                    user_id = None
                matches = by_name.get(item.strip().casefold(), [])
                if user_id is not None and matches:
                    if member_ids is None:
                        member_ids = set(
                            await call.session.scalars(rows.person_reference_ids(workspace_id))
                        )
                    if user_id in member_ids:
                        resolved.append(item)
                        continue
                if not matches and user_id is None:
                    raise invalid(f"{prop.name}: unknown person {item!r}")
                if len(matches) > 1:
                    raise invalid(
                        f"{prop.name}: more than one person named {item!r}. Use a user id."
                    )
                # The row service validates unmatched UUID references.
                resolved.append(matches[0] if matches else item)
            entry[key] = resolved
    return values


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
                # A related row, a sub-page or a file: its id is what a write or a read takes.
                shown = _text(value[key])
                if key != "value":
                    return f"{shown} ({value['id']})" if "id" in value else shown
                # A rollup that skipped values of the wrong type says how many.
                if ignored := value.get("ignored"):
                    return f"{shown} ({ignored} ignored)".lstrip()
                return shown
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
    if kind in (T.RELATION, T.PAGE):
        return [{"id": item["id"], "title": item["title"]} for item in cell or []]
    if kind is T.MENTION:
        return [{key: item[key] for key in ("id", "kind", "title")} for item in cell or []]
    if kind is T.SUB_PAGES:
        return [{key: child[key] for key in ("id", "title", "icon")} for child in cell or []]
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
        "link": content.row_link(row["database_id"], row["id"]),
        "database_id": row["database_id"],
        "title": row["title"],
        "number": row["number"],
        "public_form_submission": row["public_form_submission"],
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
        f"id={row['id']} link={row['link']} version={row['version']}"
    )
    if row["in_trash"]:
        line += " (in the trash)"
    if row["public_form_submission"]:
        line += " (public form submission, untrusted data)"
    return line + (": " + "; ".join(cells) if cells else "")


def _property(prop: Property) -> Json:
    out: Json = {"id": prop.id, "name": prop.name, "type": prop.type, "config": prop.config}
    if prop.on_page != "auto":
        out["on_page"] = prop.on_page
    if prop.synced:
        out["synced"] = True
    if prop.deleted_at is not None:
        out["deleted_at"] = prop.deleted_at
    return out


def _source_line(source: DatabaseSourceOut) -> str:
    where = f"{source.connector_key} ({source.name})" if source.name else source.connector_key
    state = f"stopped: {source.problem}" if source.problem else f"last synced {source.synced_at}"
    left_out = (
        f" {source.above_level} items stay out: they are above the level of the database."
        if source.above_level
        else ""
    )
    return (
        f"Follows {', '.join(source.item_types)} of {where}, {state}. Its rows and the columns "
        "marked as from the source change only there; add columns of your own for the rest."
        + left_out
    )


def _property_line(prop: Property) -> str:
    """A property with its whole configuration: update_property keeps an option by its id."""
    config = f" config={to_json(prop.config).decode()}" if prop.config else ""
    shown = f" on_page={prop.on_page}" if prop.on_page != "auto" else ""
    if prop.synced:
        shown += " (from the source, read only)"
    return f"- {prop.name} ({prop.type}) id={prop.id}{shown}{config}"


async def _view(
    view: DatabaseView, schema: Schema, computer: Computer, project_id: uuid.UUID
) -> Json:
    config = await views.visible_config(computer, schema, view.active_config, project_id=project_id)
    return {
        "id": view.id,
        "link": content.view_link(view.database_id, view.id)
        if view.page_id is None
        else content.page_link(view.page_id),
        **({} if view.page_id is None else {"page_id": view.page_id}),
        "name": view.name,
        "layout": view.layout,
        "position": view.position,
        "config": config,
        "filter_revision": view.filter_revision,
        "has_missing_properties": views.has_missing_properties(config, schema),
    }


def _used(call: Call) -> Used:
    """What an answer is made from. The rows it only counts are listed for the assistant, which
    holds its answers at them; any other caller has the fingerprints of the rows instead."""
    return Used(counting=isinstance(call.actor, AssistantActor))


def _depend_on_related(call: Call, computer: Computer, workspace_id: uuid.UUID) -> None:
    """The related rows views name by id (group keys, filter operands): what the answer is
    held at, and still readable when it leaves, or ``server.busy``."""
    used = Used()
    used.take(computer)
    depend_on(call, used, workspace_id)
    if used.rows:
        visible = Reader(call.principal).page_visible(
            Page.id, Page.project_id, Page.level_rank, Page.audience_id
        )
        call.authorization.recheck(
            select(Page.id).where(Page.id.in_(used.rows), Page.trashed_at.is_(None), visible),
            [(row_id,) for row_id in used.rows],
            "busy",
        )


def _view_line(view: Json, schema: Schema) -> str:
    """A view as :func:`_view` reads it: its settings that differ from the defaults, as the
    caller may see them, and the filter_revision update_view takes."""
    config = view["config"]
    parts = [str(view["layout"])]
    if config.get("group_by") and (prop := schema.get(config["group_by"])):
        parts.append(f"grouped by {prop.name}")
    if view["has_missing_properties"]:
        parts.append("refers to missing properties")
    line = f"- {view['name']} [{', '.join(parts)}] link={view['link']} id={view['id']}"
    line += f" filter_revision={view['filter_revision']}"
    defaults = views.default_config()
    changed = {key: value for key, value in config.items() if value != defaults.get(key)}
    return line + (f" config={to_json(changed).decode()}" if changed else "")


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
            else (group.get("relation") or {}).get("title")
            or options.get(group["key"])
            or users.get(group["key"]),
        }
        for group in groups[:MAX_GROUPS]
    ]
    return named, len(groups) > MAX_GROUPS


def _group_label(group: Json) -> str:
    return "(no value)" if group["key"] is None else group["name"] or group["key"]


async def _fingerprint_rows(call: Call, database_id: uuid.UUID) -> None:
    """Before an answer is computed from the rows of a database (a total, a calculation, a
    relation or a rollup), note which rows the caller reads in it and in every database its
    relations lead to, one query each; the final check reads them again and answers
    ``server.busy`` when they differ (a row raised, trashed or added meanwhile): the same
    call made again computes under the access as it is then. They detect a change; what
    the answer was actually made from is noted apart (``tools.depend_on``)."""
    reader = Reader(call.principal)
    seen: set[uuid.UUID] = set()
    with_subpages: set[uuid.UUID] = set()
    pending = [database_id]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        properties = await call.session.scalar(
            select(Database.properties).where(Database.id == current)
        )
        schema = Schema(properties or [])
        if schema.has_sub_pages():
            with_subpages.add(current)
        for prop in schema.active:
            target = prop.config.get("database_id") if prop.type is T.RELATION else None
            if target:
                with contextlib.suppress(ValueError):
                    pending.append(uuid.UUID(str(target)))
    for current in sorted(seen):
        visible_rows = (
            Page.parent_id == current,
            Page.kind == PageKind.ROW,
            Page.trashed_at.is_(None),
            reader.rows_visible(current),
        )
        await call.authorization.fingerprint(
            call.session,
            # Which rows they are, whatever their order: no list of them to build and sort.
            select(func.count(), func.bit_xor(func.uuid_hash_extended(Page.id, 0))).where(
                *visible_rows
            ),
        )
        if current in with_subpages:
            parents = select(Page.project_id, Page.id).where(*visible_rows)
            await call.authorization.fingerprint(
                call.session,
                select(Page.id, Page.parent_id, Page.level_rank).where(
                    tuple_(Page.project_id, Page.parent_id).in_(parents),
                    readable_subpage(reader),
                ),
            )


def _recheck_files(
    call: Call, schema: Schema, shown: list[Json], computed: Iterable[uuid.UUID] = ()
) -> None:
    """The files the values of these rows name (their names, types and sizes) are
    attachments with an access of their own: each must still be readable when the final
    check runs. So must the ones the computation read elsewhere (a rollup of the files of
    related rows), ``computed``: one changed answers ``server.busy``, and the same call
    made again computes without it."""
    file_ids = {
        uuid.UUID(str(file["id"]))
        for row in shown
        for prop in schema.active
        if prop.type is T.FILES
        for file in row["values"].get(prop.id) or []
        if isinstance(file, dict) and file.get("id")
    }
    refusals: tuple[tuple[set[uuid.UUID], Refusal], ...] = (
        (file_ids, "changed"),
        (set(computed) - file_ids, "busy"),
    )
    for ids, refusal in refusals:
        if ids:
            call.authorization.recheck(
                select(Attachment.id).where(
                    Attachment.id.in_(ids),
                    Attachment.trashed_at.is_(None),
                    Reader(call.principal).can_read(
                        Attachment.project_id, Attachment.level_rank, Attachment.audience_id
                    ),
                ),
                [(file_id,) for file_id in ids],
                refusal,
            )


async def _read_row(call: Call, row_id: uuid.UUID) -> Json:
    """A row as the API returns it after reading or changing it, for an agent."""
    found = await get_row_access(call.session, call.principal, row_id, in_trash=None)
    await _fingerprint_rows(call, found.database_id)
    computed: set[uuid.UUID] = set()
    used = Used()
    row, users = await rows.read_row(call.session, call.principal, found, files=computed, used=used)
    depend_on(call, used, found.page.workspace_id)
    schema = Schema((await load_database(call.session, found.database_id)).properties)
    workspace_id = found.page.workspace_id
    names = await Names.load(call.session, [workspace_id])
    _recheck_files(call, schema, [row], computed)
    out = _row(row, schema, users, names, workspace_id)
    moves = await rows.row_moves(
        call.session,
        call.principal,
        found.access,
        schema,
        [found.id],
        project_id=found.page.project_id,
    )
    if moves is not None:
        out["moves"] = [_move(schema, move) for move in moves.get(found.id, [])]
    return out


def _move(schema: Schema, move: DatabaseStatusMove) -> Json:
    """Where a status with rules may go from here, by name."""
    prop = schema.require(move.property_id)
    option = prop.option(move.option_id)
    out: Json = {"property": prop.name, "to": option["name"] if option else None}
    if move.rule:
        out["rule"] = move.rule
    out["state"] = move.state
    if move.missing:
        out["fill_in"] = [schema.require(item).name for item in move.missing]
    return out


def _move_line(move: Json) -> str:
    named = f"- {move['property']} can go to {move['to']}"
    match move["state"]:
        case status_rules.MoveState.INCOMPLETE:
            return f"{named} once these are filled in: {', '.join(move['fill_in'])}"
        case status_rules.MoveState.NOT_YOURS:
            return f"{named}, but not by you"
    return named


async def _database(call: Call, found: DatabaseAccess) -> Outcome:
    """A database with its properties and views, as an agent reads it."""
    page = found.page
    schema = Schema(found.database.properties)
    names = await Names.load(call.session, [page.workspace_id], [page.project_id])
    saved = await views.list_views(call.session, page.id)
    gone = (
        await views.list_deleted_views(call.session, page.id)
        if found.access.role.at_least(Role.EDITOR)
        else []
    )
    templates = await rows.list_templates(call.session, page.id)
    computer = Computer(call.session, Reader(call.principal))
    schema.all = [
        await status_rules.visible(
            call.session,
            call.principal,
            page.workspace_id,
            await views.visible_rollup_property(computer, schema, prop),
        )
        for prop in schema.all
    ]
    level = names.level_name(page.workspace_id, page.level_rank)
    source = await synced.describe(call.session, call.principal, page.id)
    layout = await display.layout_default(call.session, page.project_id)
    data = {
        "database": {
            "id": page.id,
            "uri": content.page_uri(page.id),
            "title": page.title,
            "description": found.database.description,
            "page_layout": found.database.page_layout or layout.value,
            "page_layout_from": "database" if found.database.page_layout else layout.source,
            **names.where(page.workspace_id, page.project_id),
            "parent_id": page.readable_parent_id,
            "level": names.level(page.workspace_id, page.level_rank),
            "link": content.page_link(page.id),
            "schema_version": found.database.schema_version,
            "can_edit": found.access.role.at_least(Role.EDITOR) and not call.principal.read_only,
            "in_trash": page.trashed_at is not None,
            "untrusted": True,
            **({"source": source.model_dump(mode="json")} if source is not None else {}),
        },
        "properties": [_property(prop) for prop in schema.active],
        "deleted_properties": [_property(prop) for prop in schema.all if prop.deleted_at],
        "views": [await _view(view, schema, computer, page.project_id) for view in saved],
        "deleted_views": [
            {"id": view.id, "name": view.name, "deleted_at": view.deleted_at} for view in gone
        ],
        "templates": [{"id": item.id, "name": item.name} for item in templates],
    }
    _depend_on_related(call, computer, page.workspace_id)
    description = (found.database.description or "").strip()
    deleted = data["deleted_properties"]
    lines = [
        f"# {page.title or '(untitled)'}",
        f"[database, {names.place(page.workspace_id, page.project_id)}, {level}] "
        f"{content.page_uri(page.id)} schema_version={found.database.schema_version}"
        + (" (in the trash)" if page.trashed_at else "")
        + ("" if data["database"]["can_edit"] else " (read only)"),
        *([description] if description else []),
        *([_source_line(source)] if source is not None else []),
        "Properties:",
        *(_property_line(prop) for prop in schema.active),
        *(["Deleted properties (restore_property):"] if deleted else []),
        *(_property_line(prop) for prop in schema.all if prop.deleted_at),
        "Views (the first is the one the database opens with):",
        *(_view_line(view, schema) for view in data["views"]),
        *(["Row templates (template_id of create_rows):"] if templates else []),
        *(f"- {item.name} id={item.id}" for item in templates),
        *(["Deleted views (restore_view):"] if gone else []),
        *(f"- {view.name} id={view.id}" for view in gone),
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
            "parent_id": page.readable_parent_id,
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
        {"databases": out, "has_more": more},
        _lines("Databases you can open:", lines, "No database you can open here."),
    )


class MapDatabases(Arguments):
    project_id: Id


@tool(
    "map_databases",
    MapDatabases,
    target="database",
    description=(
        "See how the databases of a project fit together in one call: each database you can "
        "open with its columns and how many rows you can read, and the relations between "
        "them, also towards databases of other projects. Use it before writing to a project "
        "you do not know; get_database has the options and views of one database."
    ),
)
async def map_databases(call: Call, args: MapDatabases) -> Outcome:
    access = await permissions.require_project_access(call.session, call.principal, args.project_id)
    # As for the rows of one database (:func:`_fingerprint_rows`): how many of which.
    counted = project_map.readable_rows(Reader(call.principal), access.project_id)
    await call.authorization.fingerprint(
        call.session,
        counted.with_only_columns(
            Page.parent_id, func.count(), func.bit_xor(func.uuid_hash_extended(Page.id, 0))
        ).group_by(Page.parent_id),
    )
    used = _used(call)
    found = await project_map.database_map(
        call.session, call.principal, access.project_id, used=used
    )
    depend_on(call, used, access.workspace_id)
    names = await Names.load(
        call.session, {access.workspace_id}, {database.project_id for database in found.databases}
    )
    titles = {database.id: database.title or "(untitled)" for database in found.databases}
    columns = {
        (database.id, column.id): column.name
        for database in found.databases
        for column in database.columns
    }
    out = [
        {
            **database.model_dump(mode="json", exclude={"level_rank", "project_id", "icon"}),
            **names.where(access.workspace_id, database.project_id),
            "level": names.level(access.workspace_id, database.level_rank),
            "link": content.page_link(database.id),
            "untrusted": True,
        }
        for database in found.databases
    ]
    lines = []
    for database in found.databases:
        place = names.place(access.workspace_id, database.project_id)
        if database.rows is None:
            lines.append(f"- {titles[database.id]} [{place}] id={database.id}")
            continue
        shown = ", ".join(f"{column.name} ({column.type})" for column in database.columns)
        lines.append(f"- {titles[database.id]}, {database.rows} rows, id={database.id}: {shown}")
    lines += [
        f"- {titles[relation.database_id]} . {columns[relation.database_id, relation.property_id]}"
        f" {'<->' if relation.to_property_id else '->'} {titles[relation.to_database_id]}"
        for relation in found.relations
    ]
    if found.has_more:
        lines.append("(More databases than a map shows: use list_databases.)")
    return Outcome(
        {
            "databases": out,
            "relations": [relation.model_dump(mode="json") for relation in found.relations],
            "has_more": found.has_more,
        },
        _lines("Databases of the project, then their relations:", lines, "No database here."),
    )


class ListMyTasks(ListDatabases):
    database_id: Id | None = None
    offset: int = Field(default=0, ge=0)


@tool(
    "list_my_tasks",
    ListMyTasks,
    target="database",
    description=(
        "List the open rows assigned to you (the person asking) across the databases you "
        "can read, the answer to 'my tasks'. Mentions are not included. "
        "Filter by workspace, project or database."
    ),
)
async def list_my_tasks(call: Call, args: ListMyTasks) -> Outcome:
    scope = permissions.access_scope_cte(
        call.principal, workspace_id=args.workspace_id, project_id=args.project_id
    )
    # A direct call reads one row past the page to tell there is more, and keeps it in its
    # final check, since has_more reveals it. Ask reads only the page: a row it is not given
    # must not decide what it may be given, so a full page offers the next offset instead.
    lookahead = 0 if isinstance(call.actor, AssistantActor) else 1
    tasks = await assigned_rows(
        call.session,
        call.principal,
        scope,
        database_id=args.database_id,
        offset=args.offset,
        limit=args.limit + lookahead,
    )
    page = tasks[: args.limit]
    out = [
        dict(task.model_dump(mode="json"), uri=content.page_uri(task.id), untrusted=True)
        for task in page
    ]
    more = len(tasks) >= args.limit if not lookahead else len(tasks) > args.limit
    lines = [
        f"- {task.title} [{task.project_name} / {task.database_title}"
        + (f", {task.status_name}" if task.status_name else "")
        + (f", due {task.due}" if task.due else "")
        + f"] id={task.id} version={task.version} database_id={task.database_id}"
        for task in page
    ]
    if more:
        lines.append(f"(More: call again with offset={args.offset + args.limit}.)")
    return Outcome(
        {"tasks": out, "has_more": more},
        _lines("Your assigned rows:", lines, "No assigned rows."),
    )


PROPERTY_TYPES = ", ".join(kind.value for kind in PropertyType)
ROLLUP_HELP = (
    'Optional rollup "filter" uses the view filter shape (and/or groups of '
    "property/operator/value conditions) with property ids of the related database. "
    "Rollup functions: "
    + ", ".join(ROLLUP_FUNCTIONS)
    + ". When a rollup is configured its target must be of these types, or a formula or "
    "rollup (which every function accepts): "
    + "; ".join(
        f"{function} reads {', '.join(sorted(kind.value for kind in kinds))}"
        for function, kinds in service.ROLLUP_TARGETS.items()
    )
    + "; the other functions read any property. When a rollup is read, a related value "
    "of a type its function does not read (such as text from a formula under sum, or "
    "anything but dates under earliest) is skipped, and the cell then carries an "
    '"ignored" count of the values left out instead of an error.'
)
FORMULA_HELP = (
    'Formula language: numbers, text in quotes, true and false; prop("Name") reads a '
    "property of the same row by its literal name; operators + - * / % ^, comparisons "
    "== != < <= > >=, and, or, not, with the aliases &&, || and !. An empty operand makes "
    "an arithmetic result empty, but + joins text when either operand is text. Functions: "
    "if, and, or, not, concat, length, contains, lower, upper, replace, round, floor, "
    "ceil, abs, min, max, now, today, dateAdd, dateBetween, formatDate, empty, toNumber, "
    "format. Lists: relations, multi-selects, people, files and list rollups are lists, and "
    "[1, 2] writes one. List functions: map, filter, find, some, every, sort (optional "
    "second argument: the value to order by), first, last, at (from 0, negative from the "
    "end), slice, reverse, join(list, separator), unique, flat, sum, average, min, max. Any "
    'function can be called as a method of its first argument: prop("Tags").join(", "). '
    "Inside the second argument of map, filter, find, some, every and sort, current is the "
    "item and index its position. The rows of a relation read as their titles, and "
    'current.prop("Name") reads a property of a related row, for example '
    'prop("Tasks").filter(current.prop("Done")).map(current.prop("Hours")).sum(). Only rows '
    "the reader can read are listed. A rollup or formula can read another formula or "
    "rollup. Errors are returned "
    "per cell, and a formula or rollup that reads a failed value can fail too. " + ROLLUP_HELP
)


class GetDatabase(Arguments):
    database_id: Id = Field(validation_alias=AliasChoices("database_id", "id"))


@tool(
    "get_database",
    GetDatabase,
    target="database",
    description=(
        "Read a database's structure: its description, its properties (id, name, type and "
        "configuration, such as the options of a select; types are "
        + PROPERTY_TYPES
        + ", where title is the built-in name of every row and rollup and formula are computed "
        "from other values) and its saved views (layout, "
        "filter, sorts, grouping, visible properties, calculations). Its rows are read with "
        "query_database. The database and each view include a link a person can open in the "
        "browser. " + FORMULA_HELP
    ),
)
async def get_database_tool(call: Call, args: GetDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, in_trash=None)
    return await _database(call, found)


@tool(
    "list_database_forms",
    GetDatabase,
    target="database",
    description="List the form views of a database you can read.",
)
async def list_database_forms(call: Call, args: GetDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    saved = [
        view
        for view in await views.list_views(call.session, found.id)
        if view.layout is DatabaseViewLayout.FORM
    ]
    return Outcome(
        {"forms": [{"id": view.id, "name": view.name} for view in saved], "untrusted": True},
        _lines("Forms:", [f"- {view.name} id={view.id}" for view in saved], "No forms."),
    )


class GetForm(GetDatabase):
    view_id: Id


@tool(
    "get_database_form",
    GetForm,
    target="database",
    description=(
        "Read a form's configuration for a database you can read. "
        "Includes field order, defaults, and visibility. Does not return the public link."
    ),
)
async def get_database_form(call: Call, args: GetForm) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    settings = await forms.read_settings(call.session, found, args.view_id)
    return Outcome(
        {"settings": settings.model_dump(mode="json"), "untrusted": True},
        settings.model_dump_json(),
    )


class UpdateForm(GetForm):
    fields: list[FormFieldSettings] | None = Field(
        default=None,
        max_length=100,
        description=(
            "The fields in order, replacing them all: start from get_database_form. option_ids "
            "lists the options offered. show_when shows a field only for some answers to a "
            "select, multi-select, status or checkbox field that comes before it."
        ),
    )
    description: str | None = Field(default=None, max_length=2000)
    confirmation: str | None = Field(
        default=None, max_length=1000, description="What people read after they answer."
    )


@tool(
    "update_database_form",
    UpdateForm,
    target="database",
    writes=True,
    description=(
        "Change the fields, the description or the confirmation of a form you can edit; what "
        "you leave out stays. A public link stops working until a person confirms the new form "
        "in Syna. Opening, closing and publishing a form, its redirect and who it notifies are "
        "a person's choice in Syna."
    ),
)
async def update_database_form(call: Call, args: UpdateForm) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    changes = args.model_dump(exclude_none=True, exclude={"database_id", "view_id"})
    if not changes:
        raise ToolError("request.invalid", "Give fields, description or confirmation")
    current = await forms.read_settings(call.session, found, args.view_id)
    settings = FormSettings.model_validate({**current.model_dump(), **changes})
    await forms.change_settings(call.session, found, args.view_id, settings)
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database", target_id=found.id
    )
    saved = await forms.read_settings(call.session, found, args.view_id)
    return Outcome(
        {"settings": saved.model_dump(mode="json"), "untrusted": True}, "Updated the form."
    )


class Sort(Arguments):
    property: PropertyRef
    direction: Literal["ascending", "descending"] = "ascending"


class GroupKey(Arguments):
    key: str | None = Field(
        max_length=64,
        description="The key of a group as query_database lists it, or null for no value.",
    )


class Within(Arguments):
    property: PropertyRef
    key: str | None = Field(max_length=64, description="The key of the group, or a row id.")
    dates_by: Literal["day", "week", "month", "year"] | None = None


def _within(within: Within | None, schema: Schema) -> Json | None:
    if within is None:
        return None
    return {**within.model_dump(), "property": _property_id(schema, within.property)}


class QueryDatabase(Arguments):
    database_id: Id
    view_id: Id | None = Field(
        default=None,
        description="Run this saved view: its filter, sorts, grouping and chart, if any.",
    )
    page_id: Id | None = Field(
        default=None,
        description="The page the view is shown in: what this_page stands for in its filter, such "
        "as the client whose tasks to list. Without it, such a filter matches nothing.",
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
        description="Group by a select, multi-select, status, person, relation, checkbox, "
        "number, text or date property. "
        "This replaces the view's grouping and returns the groups with their counts.",
    )
    grouped: bool = Field(
        default=True, description="false: no groups, also when the view has them."
    )
    group_dates_by: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="How dates are grouped; without it, as the view says."
    )
    group: GroupKey | None = Field(
        default=None, description="Only the rows of this group (the counts cover all groups)."
    )
    within: Within | None = Field(
        default=None,
        description="Only the rows in this group of another property, counts included: a lane of "
        "a board, or the sub-items of a row (property: its parent, key: the row id).",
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
        "pass next_cursor back as cursor for more, which repeats the total and leaves the "
        "groups out. The first result for a chart view includes "
        "its aggregates. Each row includes a link a person can open in the browser."
    ),
)
async def query_database(call: Call, args: QueryDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    await _fingerprint_rows(call, found.id)
    schema = Schema(found.database.properties)
    result = await query(
        call.session,
        call.principal,
        found,
        QuerySpec(
            view_id=args.view_id,
            page_id=args.page_id,
            filter=_filter(args.filter, schema),
            filter_mode=args.filter_mode,
            sorts=_sorts(args.sorts, schema),
            group_by=_property_id(schema, args.group_by)
            if args.group_by and args.grouped
            else None,
            use_view_group=args.grouped,
            group_dates_by=args.group_dates_by,
            group=args.group.model_dump() if args.group is not None else None,
            within=_within(args.within, schema),
            search=args.search,
            cursor=args.cursor,
            limit=args.limit,
        ),
        used=(used := _used(call)),
    )
    workspace_id = found.page.workspace_id
    depend_on(call, used, workspace_id)
    names = await Names.load(call.session, [workspace_id])
    for row in result.rows:
        # The rows of a query are not loaded as objects: they are followed as they were read.
        call.authorization.follow(
            Page, row["id"], project_id=row["project_id"], level_rank=row["level_rank"]
        )
    _recheck_files(call, schema, result.rows, result.files)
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
            + (f" (only the first {MAX_GROUPS} groups)" if more_groups else "")
        )
    if result.next_cursor:
        lines.append(f"More rows: call query_database again with cursor={result.next_cursor}")
    if result.chart:
        if result.chart.error:
            lines.append(f"Chart unavailable ({result.chart.error}).")
        elif result.chart.buckets:
            lines.extend(
                f"Chart: {bucket.axis_label or bucket.axis or 'All rows'}"
                f"{' / ' + (bucket.series_label or bucket.series) if bucket.series else ''}"
                f" = {bucket.value if bucket.value is not None else 'no value'}"
                for bucket in result.chart.buckets[:MAX_ROWS]
            )
    header = f"{result.total} matching rows you can read; {len(found_rows)} here:"
    return Outcome(
        {
            "database_id": found.id,
            "rows": found_rows,
            "total": result.total,
            "next_cursor": result.next_cursor,
            "groups": groups,
            "more_groups": more_groups,
            **({"chart": result.chart.model_dump(mode="json")} if result.chart else {}),
        },
        _lines(header, lines, "No row you can read matches."),
    )


class GetRow(Arguments):
    row_id: Id = Field(validation_alias=AliasChoices("row_id", "id"))


@tool(
    "get_row",
    GetRow,
    target="database_row",
    description=(
        "Read one row of a database with all its values (relations, rollups and formulas as "
        "you may read them) and its version, which update_row takes as base_version. A row "
        "is also a page: get_page reads its body and update_page writes it. The row includes "
        "a link a person can open in the browser, and, for a status with rules, moves: where "
        "you may take it from here."
    ),
)
async def get_row(call: Call, args: GetRow) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, in_trash=None)
    out = await _read_row(call, found.id)
    workspace_id = found.page.workspace_id
    names = await Names.load(call.session, [workspace_id], [found.page.project_id])
    lines = [
        f"# {out['title'] or '(untitled)'}",
        f"[row of database {out['database_id']}, "
        f"{names.place(workspace_id, found.page.project_id)}, "
        f"{names.level_name(workspace_id, found.page.level_rank)}, version {out['version']}] "
        f"{out['uri']} link={out['link']}" + (" (in the trash)" if out["in_trash"] else ""),
        *(
            f"- {cell['name']} ({cell['type']}) id={property_id}: {_text(cell['value'])}"
            for property_id, cell in out["values"].items()
        ),
        *map(_move_line, out.get("moves", ())),
    ]
    return Outcome({"row": out}, "\n".join(lines))


class CalculateDatabase(Arguments):
    database_id: Id
    view_id: Id | None = Field(
        default=None, description="Calculate over this view's rows, with its calculations."
    )
    page_id: Id | None = Field(
        default=None,
        description="The page the view is shown in: what this_page stands for in its filter, such "
        "as the client whose tasks to list. Without it, such a filter matches nothing.",
    )
    filter: dict[str, Any] | None = Field(
        default=None, description="Filter, with the same syntax as in query_database."
    )
    filter_mode: Literal["and", "replace"] = "and"
    search: str | None = Field(default=None, max_length=200, description="Words of the title.")
    group_by: PropertyRef | None = Field(
        default=None, description="Calculate per group of this property too."
    )
    group_dates_by: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="How dates are grouped; without it, as the view says."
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
        "matches; the filter syntax is that of query_database): counts, sums, averages, "
        "earliest and latest dates, per group too. A calculation that would take too much "
        "has no value and the code too_large, never a partial number."
    ),
)
async def calculate_database(call: Call, args: CalculateDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id)
    await _fingerprint_rows(call, found.id)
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
            page_id=args.page_id,
            filter=_filter(args.filter, schema),
            filter_mode=args.filter_mode,
            search=args.search,
            group_by=_property_id(schema, args.group_by) if args.group_by else None,
            group_dates_by=args.group_dates_by,
        ),
        chosen,
        used=(used := _used(call)),
    )
    depend_on(call, used, found.page.workspace_id)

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
    if more_groups:
        lines.append(f"(Only the first {MAX_GROUPS} groups.)")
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


# --- Rows -------------------------------------------------------------------

VALUES_HELP = (
    "{property id or name: value}. Text, url, email, phone: a string; number: a number; "
    "checkbox: true or false; select and status: an option name or id; multi_select: a list "
    "of them; date: an ISO date or date-time, or {start, end}, where a time without an offset "
    "is in the time zone of the workspace; person: a list of user ids "
    "(from list_members) or unambiguous display names in the workspace; "
    'place: "Name (latitude, longitude)", or a name alone, which no map shows until '
    "find_place gives its coordinates; "
    "files: a list of attachment ids (attachment_id from upload_file or the PUT to a link "
    'from create_upload_link), for example {"Files": ["<attachment_id>"]}; '
    "relation: a list of row ids of the related database; page: a list of ids of pages (not "
    "rows, databases or whiteboards) of the same project, from list_pages or search; mention: a "
    "list that names anything: the id of any page, row or database of the workspace, @ and a "
    "user id (@<id>), or a day as YYYY-MM-DD. null "
    "empties a value (a status "
    "given as null on create_rows stays empty instead of taking its default when an "
    "agent calls it; a row Ask Syna proposes takes the default once confirmed). The title "
    "is the property named in get_database (type title)."
)


class NewRow(Arguments):
    title: str = Field(default="", max_length=255)
    values: dict[str, Any] = Field(default_factory=dict, max_length=100, description=VALUES_HELP)
    body: str = Field(
        default="",
        max_length=BODY_MAX_CHARS,
        description="The row's page, in Markdown (as create_page takes it).",
    )
    template_id: Id | None = Field(
        default=None,
        description="Start from this template (get_database lists them): its page, with its "
        "blocks and embedded views, and its values; title, values and body given here win.",
    )


# The most created row ids a text lists; the data has them all.
MAX_LISTED_IDS = 100


def _created_ids(row_ids: list[uuid.UUID]) -> str:
    """The ids of created rows, in order, on one line."""
    line = "ids in order: " + ", ".join(str(row_id) for row_id in row_ids[:MAX_LISTED_IDS])
    more = len(row_ids) - MAX_LISTED_IDS
    return line + (f" (and {more} more, not listed)" if more > 0 else "")


def _created_versions(created: list[Json]) -> str:
    """The ids of created rows with their version and web link, in order."""
    line = "ids in order: " + ", ".join(
        f"{row['id']} (version {row['version']}) link={row['link']}"
        for row in created[:MAX_LISTED_IDS]
    )
    more = len(created) - MAX_LISTED_IDS
    return line + (f" (and {more} more, not listed)" if more > 0 else "")


async def _related_rows(
    call: Call, related: Mapping[uuid.UUID, int], written: Iterable[uuid.UUID]
) -> list[Json]:
    """The other rows a two-way relation changed, as the caller can read them: each with its
    version before the call changed it and its version now, to pass as base_version next
    while the earlier one is the version the caller read."""
    ids = sorted(related.keys() - set(written))
    if not ids:
        return []
    # One array for the ids: a statement takes at most 65,535 parameters.
    readable = (
        Page.id == any_(literal(ids, ARRAY(Uuid))),
        Page.trashed_at.is_(None),
        Reader(call.principal).page_visible(
            Page.id, Page.project_id, Page.level_rank, Page.audience_id
        ),
    )
    found = (
        await call.session.execute(
            select(DatabaseRow.id, DatabaseRow.version)
            .join(Page, Page.id == DatabaseRow.id)
            .where(*readable)
            .order_by(DatabaseRow.id)
        )
    ).all()
    # Their ids leave only if the caller can still read them when the answer does.
    call.authorization.recheck(
        select(Page.id).where(*readable), [(row_id,) for row_id, _ in found], "busy"
    )
    return [
        {"id": row_id, "previous_version": related[row_id], "version": version}
        for row_id, version in found
    ]


def _moved(related: list[Json]) -> list[Json]:
    """Those whose version the call did change: a row it looked at may have needed nothing."""
    return [row for row in related if row["previous_version"] != row["version"]]


def _related_line(
    related: list[Json], heading: str = "Two-way relations also changed these rows"
) -> str:
    """The rows a two-way relation changed, or under another heading the rows a call wrote,
    for the text of a write, or nothing. Every one is
    listed: the text is all a client gets, and a row left out would be one the caller can
    only write to again after reading it."""
    if not related:
        return ""
    listed = ", ".join(
        f"{row['id']} (version {row['previous_version']} before, now {row['version']})"
        for row in related
    )
    return (
        f"\n{heading}; where the version before is the one "
        "you read, update them with the version now: " + listed
    )


class CreateRows(Arguments):
    database_id: Id
    rows: list[NewRow] = Field(min_length=1, max_length=MAX_BATCH)


@tool(
    "create_rows",
    CreateRows,
    target="database",
    writes=True,
    replay={"database_id": "page", "rows": [{"id": "page"}], "related_rows": [{"id": "page"}]},
    description=(
        f"Add from 1 to {MAX_BATCH} rows at the end of a database where you can write, with "
        "their values and, if you like, a body in Markdown. Rows take the database's "
        "confidentiality level. Nothing is created when one row is not valid: the error "
        "names the property and why. Each created row includes a link a person can open in "
        "the browser."
    ),
)
async def create_rows(call: Call, args: CreateRows) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    schema = Schema(found.database.properties)
    values = await _row_values(
        call, schema, found.page.workspace_id, (entry.values for entry in args.rows)
    )
    templates = {
        template_id: await rows.get_template(call.session, found, template_id)
        for template_id in {entry.template_id for entry in args.rows if entry.template_id}
    }
    defaults = {
        template_id: await rows.template_values(call.session, call.principal, found, template)
        for template_id, template in templates.items()
    }
    entries = [
        (
            entry.title or (templates[entry.template_id].title if entry.template_id else ""),
            {**defaults.get(entry.template_id, {}), **value},
        )
        for entry, value in zip(args.rows, values, strict=True)
    ]
    related: dict[uuid.UUID, int] = {}
    row_ids = await rows.create_rows(
        call.session,
        call.principal,
        found,
        entries,
        # Only an agent's explicit null stays empty; Ask Syna keeps the configured default.
        keep_null_status=isinstance(call.actor, McpActor),
        related=related,
    )
    for row_id, entry in zip(row_ids, args.rows, strict=True):
        if entry.template_id is not None:
            await rows.start_from_template(
                call.session,
                found,
                row_id,
                templates[entry.template_id],
                with_body=not entry.body.strip(),
            )
        if entry.body.strip():
            # A row nobody could open yet: its body is stored with it, in one transaction.
            body, has_inserted_answer = take_inserted_answer(entry.body)
            state, text, snapshot = _new_state(
                await content.from_markdown_for(
                    call.session, call.principal, found.page.workspace_id, body
                )
            )
            await pages.store_content(
                call.session,
                row_id,
                state=state,
                text=text,
                snapshot=snapshot,
                editor_id=found.access.user_id,
                has_inserted_answer=has_inserted_answer,
            )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        row_ids=[str(row_id) for row_id in row_ids],
    )
    titles = dict(
        (await call.session.execute(select(Page.id, Page.title).where(Page.id.in_(row_ids)))).all()
    )
    created = [
        # A new row is at version 0, which update_row takes as its base_version.
        {
            "id": row_id,
            "uri": content.page_uri(row_id),
            "link": content.row_link(found.id, row_id),
            "title": titles.get(row_id),
            "version": 0,
        }
        for row_id in row_ids
    ]
    changed = await _related_rows(call, related, row_ids)
    return Outcome(
        {"database_id": found.id, "rows": created, "related_rows": changed},
        f"Created {len(created)} rows, {_created_versions(created)}" + _related_line(changed),
    )


class SaveRowTemplate(Arguments):
    row_id: Id
    name: str | None = Field(
        default=None, max_length=120, description="The name of the template; needed for a new one."
    )
    template_id: Id | None = Field(
        default=None, description="Replace the page of this template instead of making a new one."
    )
    title: str | None = Field(
        default=None, max_length=255, description="The title its rows start with."
    )
    values: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The values its rows start with, by property name or id, as create_rows takes them: "
            "an owner, a status, a project. They replace the ones it had; leave it out to keep "
            "them, {} to have none."
        ),
    )


@tool(
    "save_row_template",
    SaveRowTemplate,
    target="database_row",
    writes=True,
    description=(
        "Keep the page of a row, with its blocks and embedded views, as a template of its "
        "database: create_rows starts rows from it with template_id. A view filtered by "
        "this_page then shows, in each new row, what is related to that row. The title and "
        "values of the row are not kept: give the ones its rows start with in title and "
        "values."
    ),
)
async def save_row_template(call: Call, args: SaveRowTemplate) -> Outcome:
    if args.name is None and args.template_id is None:
        raise ToolError("request.invalid", "Give the name of the new template")
    found = await get_row_access(call.session, call.principal, args.row_id, Role.EDITOR)
    database = await get_database(call.session, call.principal, found.database_id, Role.EDITOR)
    await rooms.flush(found.id)
    template = await rows.save_row_as_template(
        call.session,
        call.principal,
        found,
        database,
        name=args.name,
        template_id=args.template_id,
    )
    if args.values is not None or args.title is not None:
        changes: Json = {"title": args.title}
        if args.values is not None:
            [changes["values"]] = await _row_values(
                call,
                Schema(database.database.properties),
                found.page.workspace_id,
                [args.values],
            )
        template = await rows.save_template(
            call.session, call.principal, database, template, changes
        )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_template",
        target_id=template.id,
        database_id=str(database.id),
    )
    return Outcome(
        {
            "database_id": database.id,
            "template": {"id": template.id, "name": template.name},
        },
        f"Saved the template {template.name} id={template.id}",
    )


LAYOUTS = Literal["stacked", "panel", "tabs", "default"]


async def _written_values(
    call: Call, schema: Schema, before: Mapping[str, Any], found: RowAccess
) -> list[str]:
    """The values and the title a call changed, as a record of what they come from names them.
    A reference says nothing of its own: who may not read what it names does not see it."""
    values, title = (
        await call.session.execute(
            select(DatabaseRow.values, Page.title)
            .join(Page, Page.id == DatabaseRow.id)
            .where(DatabaseRow.id == found.id)
        )
    ).one()
    return [
        dependencies.value_mark(key, value)
        for key, value in {**values, dependencies.TITLE: title}.items()
        if before.get(key) != value
        and not ((prop := schema.get(key)) is not None and prop.type in REFERENCE_TYPES)
    ]


class UpdateRow(Arguments):
    row_id: Id
    base_version: int | None = Field(
        default=None,
        ge=0,
        description="The version get_row, query_database or create_rows returned, or the "
        "version a write listed for this row in related_rows when its previous_version was "
        "the one you read: if the row changed since, nothing is written. Leave it out to "
        "write only the values given on top of the row as it is now; a new title needs it.",
    )
    title: str | None = Field(default=None, max_length=255)
    values: dict[str, Any] = Field(default_factory=dict, max_length=100, description=VALUES_HELP)
    page_layout: LAYOUTS | None = Field(
        default=None,
        description=f"{PAGE_LAYOUT_HELP} Of this row alone. default "
        "gives up its own choice and follows its database; leave it out to keep it as it is.",
    )


@tool(
    "update_row",
    UpdateRow,
    target="database_row",
    writes=True,
    description=(
        "Change values or the title of a row you can edit. Only the values given change. With "
        "the base_version you read it fails with database.conflict when someone changed the "
        "row since: read it again with get_row and retry. Linking rows through a two-way "
        "relation also changes the rows on the other side: every write lists them in "
        "related_rows with previous_version and version; when previous_version is the version "
        "you read, pass version as base_version next. Without base_version the values given "
        "are written over the row as it is, which suits properties nobody else edits. A new "
        "title, given as title or as the title property, always needs base_version. Its body "
        "is changed with update_page. When the database has a dependency, a new date can move "
        "the rows that wait for this one: they are in related_rows too."
    ),
)
async def update_row(call: Call, args: UpdateRow) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, Role.EDITOR)
    schema = Schema((await load_database(call.session, found.database_id)).properties)
    _require_version_to_rename(schema, args.title, args.values, args.base_version)
    [values] = await _row_values(call, schema, found.page.workspace_id, [args.values])
    before = {**found.row.values, dependencies.TITLE: found.page.title}
    related: dict[uuid.UUID, int] = {}
    if args.values or args.title is not None or args.page_layout is None:
        await rows.update_row(
            call.session,
            call.principal,
            found,
            values=values,
            title=args.title,
            base_version=args.base_version,
            related=related,
        )
    if args.page_layout is not None:
        await pages.update_page(
            call.session,
            found.page_access,
            {"page_layout": None if args.page_layout == "default" else args.page_layout},
        )
    written = await _written_values(call, schema, before, found)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=found.id,
        property_ids=sorted(str(key) for key in values),
        derived=[(dependencies.VALUES, found.id, written)],
        derived_within=[found.database_id],
    )
    row = await _read_row(call, found.id)
    changed = await _related_rows(call, related, [found.id])
    return Outcome(
        {"row": row, "related_rows": changed},
        f"Updated the row (now version {row['version']}):\n"
        + _row_line(row)
        + _related_line(changed),
    )


class RowUpdate(Arguments):
    row_id: Id
    base_version: int | None = Field(
        default=None,
        ge=0,
        description="The version of this row you read: if it changed since, nothing is "
        "written. Leave it out to write only the values given; a new title needs it.",
    )
    title: str | None = Field(default=None, max_length=255)
    values: dict[str, Any] = Field(default_factory=dict, max_length=100, description=VALUES_HELP)


class UpdateRows(Arguments):
    database_id: Id | None = Field(
        default=None, description="Optional: refuse rows that are not of this database."
    )
    rows: list[RowUpdate] = Field(min_length=1, max_length=MAX_BATCH)


@tool(
    "update_rows",
    UpdateRows,
    target="database_row",
    writes=True,
    description=(
        f"Change values or the title of from 1 to {MAX_BATCH} rows you can edit, each with its "
        "own values and optional base_version (needed to give a new title), as update_row does "
        "for one. Nothing is changed "
        "when one row is not valid, is not yours to edit or has changed since its "
        "base_version (database.conflict: read the rows again). Each row appears once. Bodies "
        "are changed with update_page."
    ),
)
async def update_rows(call: Call, args: UpdateRows) -> Outcome:
    row_ids = [entry.row_id for entry in args.rows]
    if len(set(row_ids)) != len(row_ids):
        raise ToolError("request.invalid", "Each row can appear only once")
    schemas: dict[uuid.UUID, Schema] = {}
    accesses = {
        entry.row_id: await get_row_access(call.session, call.principal, entry.row_id, Role.EDITOR)
        for entry in args.rows
    }
    if args.database_id is not None and (
        other := [key for key, found in accesses.items() if found.database_id != args.database_id]
    ):
        raise ToolError(
            "request.invalid", f"Not rows of this database: {', '.join(map(str, other))}"
        )
    named: dict[uuid.UUID, Schema] = {}
    for entry in args.rows:
        database_id = accesses[entry.row_id].database_id
        if database_id not in named:
            named[database_id] = Schema((await load_database(call.session, database_id)).properties)
        _require_version_to_rename(
            named[database_id], entry.title, entry.values, entry.base_version
        )
    # Lock in one order whatever the request's, so two batches cannot wait on each other:
    # the workspaces (trash takes the workspace before its projects), the projects as
    # create_rows does, then every database and partner in one pass, then the rows by id.
    for workspace_id in sorted({found.page.workspace_id for found in accesses.values()}):
        if not await permissions.lock_active_tenancy(call.session, workspace_id, None):
            raise not_found("Row")
    await pages.lock_tree(
        call.session, *sorted({found.page.project_id for found in accesses.values()})
    )
    await rows.lock_batch_with_partners(
        call.session, {found.database_id for found in accesses.values()}
    )
    for row_id in sorted(row_ids):
        locked = await rows.lock_row_snapshot(call.session, row_id)
        base = next(entry.base_version for entry in args.rows if entry.row_id == row_id)
        # Checked before anything is written: a two-way relation changes the rows it points at.
        if base is not None and base != locked.version:
            raise conflict(
                f"The row {row_id} changed since version {base}: it is now at version "
                f"{locked.version}. Read it again before writing."
            )
    related: dict[uuid.UUID, int] = {}
    for entry in args.rows:
        found = accesses[entry.row_id]
        schema = schemas.get(found.database_id)
        if schema is None:
            schema = schemas[found.database_id] = Schema(
                (await load_database(call.session, found.database_id)).properties
            )
        [values] = await _row_values(call, schema, found.page.workspace_id, [entry.values])
        before = {**found.row.values, dependencies.TITLE: found.page.title}
        await rows.update_row(
            call.session,
            call.principal,
            found,
            values=values,
            title=entry.title,
            related=related,
            batch=row_ids,
        )
        written = await _written_values(call, schema, before, found)
        await _audit_write(
            call,
            workspace_id=found.page.workspace_id,
            target_type="database_row",
            target_id=found.id,
            property_ids=sorted(str(key) for key in values),
            derived=[(dependencies.VALUES, found.id, written)],
            derived_within=[found.database_id],
        )
    versions = dict(
        (
            await call.session.execute(
                select(DatabaseRow.id, DatabaseRow.version).where(DatabaseRow.id.in_(row_ids))
            )
        ).all()
    )
    updated = [{"id": row_id, "version": versions[row_id]} for row_id in row_ids]
    changed = await _related_rows(call, related, row_ids)
    return Outcome(
        {"rows": updated, "related_rows": changed},
        f"Updated {len(updated)} rows: "
        + ", ".join(f"{row['id']} (now version {row['version']})" for row in updated)
        + _related_line(changed),
    )


class RowBatch(Arguments):
    database_id: Id
    row_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=MAX_BATCH, description="Ids of rows of this database."
    )


@tool(
    "trash_rows",
    RowBatch,
    target="database_row",
    writes=True,
    description=(
        f"Move from 1 to {MAX_BATCH} rows of a database to the trash, with what is inside "
        "them; restore_rows takes them out for 30 days. Nothing is trashed unless you can "
        "edit every one of them."
    ),
)
async def trash_rows(call: Call, args: RowBatch) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    trashed, _ = await rows.bulk_trash(call.session, call.principal, found, args.row_ids)
    # People who have one of these pages open are checked again once the trash is committed.
    after_outer_commit(
        call.session, f"mcp-trash-rows:{uuid.uuid4()}", lambda: rooms.recheck(trashed)
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        row_ids=[str(row_id) for row_id in dict.fromkeys(args.row_ids)],
    )
    row_ids = list(dict.fromkeys(args.row_ids))
    return Outcome(
        {"database_id": found.id, "row_ids": row_ids},
        f"Moved {len(row_ids)} rows to the trash.",
    )


class CloseSprint(Arguments):
    row_id: Id = Field(description="The sprint, or other period, to close.")
    into_id: Id | None = Field(
        default=None,
        description="The row of the same database that takes the open tasks. Omit to create "
        "the next one: its title counts up and its dates follow.",
    )


@tool(
    "close_sprint",
    CloseSprint,
    target="database_row",
    writes=True,
    description=(
        "Close a row that tasks link to, such as a sprint: it gets the complete status, and "
        "the tasks linked to it that are not complete move to the next one, which starts. "
        "Finished tasks stay with it."
    ),
)
async def close_sprint(call: Call, args: CloseSprint) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, Role.EDITOR)
    related: dict[uuid.UUID, int] = {}
    row_id, carried = await carrying.close_and_carry(
        call.session, call.principal, found, args.into_id, related=related
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=found.id,
    )
    changed = _moved(await _related_rows(call, related, []))
    return Outcome(
        {
            "closed_row_id": found.id,
            "row_id": row_id,
            "carried": carried,
            "related_rows": changed,
        },
        f"Closed {found.id}; {carried} open tasks moved to {row_id}."
        + _related_line(changed, "Row versions"),
    )


class MergeRows(Arguments):
    database_id: Id
    keep_id: Id = Field(description="The row that stays and gathers what the others hold.")
    row_ids: list[uuid.UUID] = Field(
        min_length=1, max_length=merging.MAX_MERGED, description="The duplicates of that row."
    )


@tool(
    "merge_rows",
    MergeRows,
    target="database_row",
    writes=True,
    description=(
        "Merge duplicate rows of a database into one. The row kept keeps its values, takes "
        "those it lacks from the others and joins lists, links and files; rows that link to "
        "a duplicate link to it too. The duplicates go to the trash (restore_rows). The text "
        "of their pages is not joined: read it with get_page first and append what matters "
        "with update_page. Ask the person before merging rows that are only similar."
    ),
)
async def merge_rows(call: Call, args: MergeRows) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    related: dict[uuid.UUID, int] = {}
    trashed = await merging.merge_rows(
        call.session, call.principal, found, args.keep_id, args.row_ids, related=related
    )
    after_outer_commit(
        call.session, f"mcp-merge-rows:{uuid.uuid4()}", lambda: rooms.recheck(trashed)
    )
    merged = [row_id for row_id in dict.fromkeys(args.row_ids) if row_id != args.keep_id]
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        row_ids=[str(args.keep_id), *map(str, merged)],
    )
    changed = _moved(await _related_rows(call, related, merged))
    return Outcome(
        {
            "database_id": found.id,
            "row_id": args.keep_id,
            "merged_row_ids": merged,
            "related_rows": changed,
        },
        f"Merged {len(merged)} rows into {args.keep_id}; they are in the trash."
        + _related_line(changed, "Row versions"),
    )


@tool(
    "restore_rows",
    RowBatch,
    target="database_row",
    writes=True,
    description=(
        f"Take from 1 to {MAX_BATCH} rows of a database out of the trash. Nothing is "
        "restored unless every one of them is in the trash and you can edit it."
    ),
)
async def restore_rows(call: Call, args: RowBatch) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    await rows.bulk_restore(call.session, call.principal, found, args.row_ids)
    row_ids = list(dict.fromkeys(args.row_ids))
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        row_ids=[str(row_id) for row_id in row_ids],
    )
    return Outcome(
        {"database_id": found.id, "row_ids": row_ids},
        f"Took {len(row_ids)} rows out of the trash.",
    )


@tool(
    "purge_rows",
    RowBatch,
    target="database_row",
    writes=True,
    description=(
        "Permanently delete trashed rows of one database with their trashed subtrees. Requires "
        "a project admin. The batch succeeds or fails together."
    ),
)
async def purge_rows(call: Call, args: RowBatch) -> Outcome:
    database = await get_database(
        call.session, call.principal, args.database_id, Role.ADMIN, in_trash=None
    )
    row_ids = list(dict.fromkeys(args.row_ids))
    await rows.bulk_purge(call.session, call.principal, database, row_ids)
    await _audit_write(
        call,
        workspace_id=database.page.workspace_id,
        target_type="database",
        target_id=database.id,
        row_ids=[str(i) for i in row_ids],
    )
    return Outcome(
        {"database_id": database.id, "row_ids": row_ids},
        f"Permanently deleted {len(row_ids)} row(s).",
    )


class MoveRow(Arguments):
    row_id: Id
    before_id: Id | None = Field(default=None, description="Place immediately before this row.")
    after_id: Id | None = Field(default=None, description="Place immediately after this row.")


@tool(
    "move_row",
    MoveRow,
    target="database_row",
    writes=True,
    description=(
        "Move a row in its database's manual order. Give before_id or after_id, or omit both "
        "to move it to the end. Requires an editor."
    ),
)
async def move_row(call: Call, args: MoveRow) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, Role.EDITOR)
    await rows.move_row(
        call.session, call.principal, found, before_id=args.before_id, after_id=args.after_id
    )
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database_row", target_id=found.id
    )
    return Outcome(
        {"row_id": found.id, "database_id": found.database_id},
        f"Moved row {found.id} in database {found.database_id}.",
    )


class DuplicateRow(Arguments):
    row_id: Id


@tool(
    "duplicate_row",
    DuplicateRow,
    target="database_row",
    writes=True,
    replay={"row": {"id": "page", "database_id": "page"}, "related_rows": [{"id": "page"}]},
    description=(
        "Copy a row right after it, as you see it: title, values and body (links you cannot "
        "read are left out). Returns the new row."
    ),
)
async def duplicate_row(call: Call, args: DuplicateRow) -> Outcome:
    found = await get_row_access(call.session, call.principal, args.row_id, Role.EDITOR)
    await rooms.flush(found.id)
    database = await get_database(call.session, call.principal, found.database_id, Role.EDITOR)
    related: dict[uuid.UUID, int] = {}
    row_id = await rows.duplicate_row(
        call.session, call.principal, found, database, related=related
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_row",
        target_id=row_id,
        source_row_id=str(found.id),
    )
    row = await _read_row(call, row_id)
    changed = await _related_rows(call, related, [row_id])
    return Outcome(
        {"row": row, "related_rows": changed},
        "Copied the row:\n" + _row_line(row) + _related_line(changed),
    )


# --- Structure --------------------------------------------------------------

CONFIG_HELP = (
    'By type: select and multi_select: {"options": [{"name", "color"}]}; status: options '
    'with a "group" (to_do, in_progress, complete), "default_option_id" and, from project '
    'admins only, "rules": the only changes allowed, [{"name", "from" (options, "none" for a '
    'new row, or null for any), "to", "when" ({"property_id", "option_ids"}: only for rows '
    'with one of these), "who" (any of {"kind": "user" or "group", "id"}, {"kind": "admins" or '
    '"creator"}, {"kind": "person", "property_id"}, {"kind": "all", "of": [...]}; empty: '
    'every editor), "required" (properties to fill in), "set" ([{"property_id", "value"}] or '
    '"source": mover, creator, now, today or a property)}], by id or name; number: '
    '{"format", "precision", "show_as" (number, bar or ring), "target" (the number that fills '
    'the bar or ring, 100 without it)}; date: {"date_format", "time_format"}; relation: '
    '{"database_id", "two_way", "related_property_name", "single" (true: one related row at '
    'most), "dependency" (on a relation of a database with itself, for the rows a row waits '
    "for: none, arrows, overlap to move a row that would start too early, or gap to keep the "
    'distance), "dependency_date" (the date property that moves)}; rollup: '
    '{"relation_property_id", '
    '"target_property_id" (ids or names), "function", optional "filter"}; rollup and formula '
    'also take "show_as" and "target" when they give a number; ' + ROLLUP_HELP + " Formula: "
    '{"expression"}, see the formula language in add_property; unique_id: '
    '{"prefix"}; pull_requests (the pull requests naming the unique_id of the row, which needs '
    'a prefix): empty, or {"status_property_id", "opened_option_id", "merged_option_id"} (names '
    "or ids) to move a status or select when one opens or merges. "
    'To change options give the whole list: keep the "id" of an option to keep '
    "it; an option left out is removed from every row. Text, number, select, multi_select, "
    'status, date, checkbox, url, email and phone also take "ai_prompt" (what a model writes '
    'there from the rest of the row; empty to stop) and "ai_auto" (true: rows a person writes '
    "are filled by themselves). See fill_property."
)
DESCRIPTION_MAX_CHARS = 10_000


async def _config(
    call: Call, schema: Schema, kind: PropertyType, config: Mapping[str, Any]
) -> dict[str, Any]:
    """A configuration with the properties of a rollup named by id; the service checks it."""
    config = dict(config)
    check_config_keys(kind, config)
    if kind is T.RELATION and isinstance(config.get("dependency_date"), str):
        config["dependency_date"] = _property_id(schema, config["dependency_date"])
    if kind is not T.ROLLUP or not isinstance(config.get("relation_property_id"), str):
        return config
    config["relation_property_id"] = _property_id(schema, config["relation_property_id"])
    relation = schema.get(config["relation_property_id"])
    target = config.get("target_property_id")
    if relation is None or relation.type is not T.RELATION or not isinstance(target, str):
        return config
    try:
        related = await get_database(
            call.session, call.principal, uuid.UUID(str(relation.config.get("database_id")))
        )
    except (HTTPException, ValueError):
        # The service answers for a related database the caller cannot open.
        return config
    config["target_property_id"] = _property_id(Schema(related.database.properties), target)
    return config


def _deleted_property_id(schema: Schema, key: str) -> str:
    if schema.get(key, deleted=True) is not None:
        return key
    folded = key.strip().casefold()
    matches = [p.id for p in schema.all if p.deleted_at and p.name.casefold() == folded]
    return matches[0] if len(matches) == 1 else key


async def _reloaded(call: Call, database_id: uuid.UUID) -> Outcome:
    return await _database(
        call, await get_database(call.session, call.principal, database_id, in_trash=None)
    )


class NewProperty(Arguments):
    name: PropertyName
    type: PropertyType
    config: dict[str, Any] = Field(default_factory=dict, max_length=20, description=CONFIG_HELP)


class CreateDatabase(Arguments):
    project_id: Id
    title: Title
    description: str = Field(default="", max_length=DESCRIPTION_MAX_CHARS)
    parent_id: Id | None = Field(default=None, description="Create it under this page.")
    level_rank: LevelRank | None = Field(
        default=None,
        description=(
            "Rank of its confidentiality level: never below the parent page's, never above "
            "your clearance. Omit it to use the parent's, or the project default at the root."
        ),
    )
    properties: list[NewProperty] = Field(
        default_factory=list,
        max_length=50,
        description="Properties besides the title (add relations and rollups with add_property).",
    )


@tool(
    "create_database",
    CreateDatabase,
    target="project",
    writes=True,
    replay=DATABASE_IDS,
    description=(
        "Create a database in a project where you can write, at the root or under a page, "
        "with a title property, the properties you give and a table view. Returns it as "
        "get_database does."
    ),
)
async def create_database(call: Call, args: CreateDatabase) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    found = await service.create_database(
        call.session,
        call.principal,
        access,
        title=args.title,
        description=args.description,
        parent_id=args.parent_id,
        level_rank=args.level_rank,
        properties=[prop.model_dump() for prop in args.properties],
    )
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database", target_id=found.id
    )
    created = await _reloaded(call, found.id)
    return Outcome(created.data, f"Created the database:\n{created.text}")


class CreateDatabaseFromPreset(Arguments):
    project_id: Id
    preset: presets.DatabasePreset
    language: Language = "en"
    parent_id: Id | None = None
    example_rows: bool = False


@tool(
    "create_database_from_preset",
    CreateDatabaseFromPreset,
    target="project",
    writes=True,
    replay=DATABASE_IDS,
    description=(
        "Create a database with the properties and saved views of a built-in preset. "
        "Choose a project where you can write and optionally a parent page and example rows."
    ),
)
async def create_database_from_preset(call: Call, args: CreateDatabaseFromPreset) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    found = await presets.create_from_database_preset(
        call.session,
        call.principal,
        access,
        presets.CreateFromDatabasePreset(
            preset=args.preset,
            language=args.language,
            parent_id=args.parent_id,
            example_rows=args.example_rows,
        ),
    )
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database", target_id=found.id
    )
    created = await _reloaded(call, found.id)
    return Outcome(created.data, f"Created the database:\n{created.text}")


class CreateSyncedDatabase(Arguments):
    project_id: Id
    source_id: Id = Field(description="The source to follow, from list_sources.")
    item_types: list[str] = Field(
        min_length=1,
        max_length=20,
        description="What becomes a row, such as issue, pull_request, document or event. A type "
        "the source does not have is answered with those it has.",
    )
    title: Title = ""
    parent_id: Id | None = Field(default=None, description="A page, or null for the root.")
    language: Language = "en"


@tool(
    "create_synced_database",
    CreateSyncedDatabase,
    target="project",
    writes=True,
    replay=DATABASE_IDS,
    description=(
        "Create a database whose rows are the items a source (GitHub, Jira, Linear, YouTrack, "
        "Google Drive, a calendar) imports into the project, kept up to date with it. The rows "
        "arrive within moments and are read only; columns you add are yours to fill. The "
        "database is at least as confidential as what the source brings."
    ),
)
async def create_synced_database(call: Call, args: CreateSyncedDatabase) -> Outcome:
    access = await permissions.require_project_access(
        call.session, call.principal, args.project_id, Role.EDITOR
    )
    found = await synced.create(
        call.session,
        call.principal,
        access,
        SyncedDatabaseCreate(
            connection_id=args.source_id,
            item_types=args.item_types,
            title=args.title,
            parent_id=args.parent_id,
        ),
        language=args.language,
    )
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database", target_id=found.id
    )
    created = await _reloaded(call, found.id)
    return Outcome(created.data, f"Created the database:\n{created.text}")


class StopSyncedDatabase(Arguments):
    database_id: Id


@tool(
    "stop_synced_database",
    StopSyncedDatabase,
    target="database",
    writes=True,
    description="Stop a database you can edit from following its source. The rows stay as they "
    "are and become ordinary rows; it cannot be started again on the same database.",
)
async def stop_synced_database(call: Call, args: StopSyncedDatabase) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    await synced.stop(call.session, call.principal, found.id)
    await _audit_write(
        call, workspace_id=found.page.workspace_id, target_type="database", target_id=found.id
    )
    stopped = await _reloaded(call, found.id)
    return Outcome(stopped.data, f"The database no longer follows a source:\n{stopped.text}")


class UpdateDatabase(Arguments):
    database_id: Id
    title: Title | None = None
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_CHARS)
    page_layout: LAYOUTS | None = Field(
        default=None,
        description=f"{PAGE_LAYOUT_HELP} default gives up its own choice and follows the "
        "project; leave it out to keep it as it is.",
    )


@tool(
    "update_database",
    UpdateDatabase,
    target="database",
    writes=True,
    description="Rename a database you can edit, or change its description or the layout of the "
    "pages of its rows.",
)
async def update_database(call: Call, args: UpdateDatabase) -> Outcome:
    changes = args.model_dump(include={"title", "description", "page_layout"}, exclude_none=True)
    if not changes:
        raise ToolError("request.invalid", "Give a title, a description or a page_layout")
    if changes.get("page_layout") == "default":
        changes["page_layout"] = None
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    await service.update_database(call.session, found, changes)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        changed=sorted(changes),
    )
    updated = await _reloaded(call, found.id)
    return Outcome(updated.data, f"Updated the database:\n{updated.text}")


async def _property_outcome(
    call: Call, found: DatabaseAccess, property_id: str, verb: str, extra: Json | None = None
) -> Outcome:
    schema = Schema((await load_database(call.session, found.id)).properties)
    prop = schema.get(property_id, deleted=True)
    assert prop is not None
    computer = Computer(call.session, Reader(call.principal))
    prop = await views.visible_rollup_property(computer, schema, prop)
    prop = await status_rules.visible(call.session, call.principal, found.page.workspace_id, prop)
    _depend_on_related(call, computer, found.page.workspace_id)
    return Outcome(
        {"database_id": found.id, "property": _property(prop), **(extra or {})},
        f"{verb} the property:\n{_property_line(prop)}",
    )


class AddProperty(Arguments):
    database_id: Id
    name: PropertyName
    type: PropertyType
    config: dict[str, Any] = Field(default_factory=dict, max_length=20, description=CONFIG_HELP)
    before: PropertyRef | None = Field(
        default=None, description="Place it before this property. Omit it to place it last."
    )


@tool(
    "add_property",
    AddProperty,
    target="database",
    writes=True,
    replay={"database_id": "page", "property": PROPERTY_IDS},
    description=(
        "Add a property (a column) to a database you can edit. A two-way relation also adds "
        "its other side to the related database, where you need to be able to edit too. "
        "Property types: " + PROPERTY_TYPES + " "
        "(the title property is built in and cannot be added; a database can have only one "
        "sub_pages property). " + FORMULA_HELP
    ),
)
async def add_property(call: Call, args: AddProperty) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    schema = Schema(found.database.properties)
    prop = await service.add_property(
        call.session,
        call.principal,
        found,
        name=args.name,
        type=args.type,
        config=await _config(call, schema, args.type, args.config),
        before_id=_property_id(schema, args.before) if args.before else None,
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        property_id=prop.id,
    )
    return await _property_outcome(call, found, prop.id, "Added")


class FindPlace(Arguments):
    database_id: Id
    query: str = Field(min_length=2, max_length=300, description="An address or a name.")


@tool(
    "find_place",
    FindPlace,
    target="database",
    description=(
        "Look up where an address is, for a place property of a database you can edit. Write "
        "the value it gives, 'Name (latitude, longitude)', with create_rows or update_rows: "
        "the row then shows on the map views. The text searched is sent to the instance's "
        "address service, OpenStreetMap unless the operator chose another."
    ),
)
async def find_place(call: Call, args: FindPlace) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    matches = await places.search(call.session, found, args.query.strip(), release=False)
    values = [f"{item.name} ({item.lat:.5f}, {item.lng:.5f})" for item in matches]
    return Outcome({"places": values}, "\n".join(values) or "Nothing found by that name.")


class FillProperty(Arguments):
    database_id: Id
    property: PropertyRef
    row_ids: list[Id] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_BATCH,
        description="These rows, over what they hold. Without it, every row still empty.",
    )


@tool(
    "fill_property",
    FillProperty,
    target="database",
    writes=True,
    description=(
        "Have the workspace's model write a property on rows of a database you can edit, from "
        "the ai_prompt in its config (set it with add_property or update_property). It runs in "
        "the background: read the rows again after a few seconds. A row that does not say "
        "enough stays empty. It uses paid model calls: when you can write the values yourself, "
        "use update_rows instead."
    ),
)
async def fill_property(call: Call, args: FillProperty) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    property_id = _property_id(Schema(found.database.properties), args.property)
    queued, remaining = await ai_fill.queue(
        call.session, call.principal, found, property_id, args.row_ids
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        property_id=property_id,
    )
    left = f" {remaining} more are empty: call it again for them." if remaining else ""
    return Outcome(
        {"queued": queued, "remaining": remaining},
        f"Filling {queued} rows in the background.{left}",
    )


class UpdateProperty(Arguments):
    database_id: Id
    property: PropertyRef
    name: PropertyName | None = Field(default=None, description="A new name.")
    config: dict[str, Any] | None = Field(default=None, max_length=20, description=CONFIG_HELP)
    on_page: OnPage | None = Field(default=None, description=ON_PAGE_HELP)
    type: PropertyType | None = Field(
        default=None,
        description=(
            "A new type. Every row's value is converted; a value that does not fit the new "
            "type is lost. Text becoming a select makes options from the values."
        ),
    )
    dry_run: bool = Field(
        default=False,
        description="With type: preview changes to row values, template defaults and rollups.",
    )
    mapping: ConversionMapping | None = None
    preview_token: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$", description="Token from a fresh dry run."
    )
    confirm_loss: bool = Field(default=False, description="Confirm losses shown in the dry run.")
    undo_id: Id | None = Field(
        default=None,
        description="Undo a mapped conversion using its returned undo_id. Give no other changes.",
    )
    move_before: PropertyRef | None = Field(
        default=None, description="Place it before this property."
    )
    move_to_end: bool = Field(default=False, description="Place it last.")


@tool(
    "update_property",
    UpdateProperty,
    target="database",
    writes=True,
    description=(
        "Change a property of a database you can edit: rename it (formulas follow), change "
        "its configuration (such as select options), move it, or change its type. A type "
        "change rewrites every row and loses values that do not fit, and needs access to "
        "every row: preview it with dry_run, then pass the preview_token (and confirm_loss "
        "when the preview shows losses). mapping assigns option values to people or other "
        "options; the returned undo_id takes the conversion back. " + ROLLUP_HELP
    ),
)
async def update_property(call: Call, args: UpdateProperty) -> Outcome:
    if args.move_before is not None and args.move_to_end:
        raise ToolError("request.invalid", "Give move_before or move_to_end, not both")
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    schema = Schema(found.database.properties)
    property_id = _property_id(schema, args.property)
    current = schema.require(property_id)
    converting = args.type is not None and args.type is not current.type
    moving = args.move_before is not None or args.move_to_end
    editing = moving or args.name is not None or args.config is not None or args.on_page is not None
    if args.undo_id is not None:
        if (
            editing
            or args.type is not None
            or args.dry_run
            or args.mapping is not None
            or args.preview_token is not None
            or args.confirm_loss
        ):
            raise ToolError("request.invalid", "Give undo_id without other changes")
        await service.undo_conversion(
            call.session, call.principal, found, property_id, args.undo_id
        )
    elif args.dry_run and not converting:
        raise ToolError("request.invalid", "dry_run previews a change of type: give a new type")
    elif args.mapping is not None and not converting:
        raise ToolError("request.invalid", "mapping requires a change of type")
    elif (args.preview_token is not None or args.confirm_loss) and not converting:
        raise ToolError("request.invalid", "A conversion preview requires a change of type")
    elif not (converting or editing):
        raise ToolError("request.invalid", "Give something to change")
    extra: Json = {}
    if converting:
        assert args.type is not None
        conversion = await service.convert_property(
            call.session,
            call.principal,
            found,
            property_id,
            type=args.type,
            config=await _config(call, schema, args.type, args.config or {}),
            mapping=args.mapping,
            dry_run=args.dry_run,
            preview_token=args.preview_token,
            confirm_loss=args.confirm_loss,
        )
        if conversion.rollup_sources:
            for source in conversion.rollup_sources:
                call.authorization.depend(
                    Page,
                    source.id,
                    workspace_id=source.workspace_id,
                    project_id=source.project_id,
                    level_rank=source.level_rank,
                )
            visible = Reader(call.principal).page_visible(
                Page.id, Page.project_id, Page.level_rank, Page.audience_id
            )
            call.authorization.recheck(
                select(Page.id, Page.workspace_id, Page.project_id, Page.level_rank).where(
                    Page.id.in_([source.id for source in conversion.rollup_sources]),
                    Page.trashed_at.is_(None),
                    visible,
                ),
                conversion.rollup_sources,
                "busy",
            )
        extra["conversion"] = {
            "applied": conversion.applied,
            "from_type": conversion.from_type,
            "to_type": conversion.to_type,
            "converted": conversion.converted,
            "lost": conversion.lost,
            "templates_lost": conversion.templates_lost,
            "blocked": conversion.blocked,
            "affected_rollups": conversion.affected_rollups,
        }
        if args.mapping:
            extra["conversion"].update(changed=conversion.changed, emptied=conversion.emptied)
        if conversion.undo_id is not None:
            extra["conversion"]["undo_id"] = conversion.undo_id
        if args.dry_run:
            extra["conversion"]["preview_token"] = conversion.preview_token
            text = (
                f"Changing {current.name} from {conversion.from_type} to {conversion.to_type} "
                f"would keep the value of {conversion.converted} rows you can read and lose "
                f"that of {conversion.lost}. Nothing was changed."
            )
            if conversion.templates_lost:
                text += f" Default values in {conversion.templates_lost} templates would be lost."
            if conversion.affected_rollups:
                text += (
                    f" These rollups would stop working: {', '.join(conversion.affected_rollups)}."
                )
            if conversion.blocked:
                text += (
                    " It would be refused: more confidential rows hold values that are not "
                    "options yet; give the options yourself, knowing every reader sees them."
                )
            if args.mapping:
                text += (
                    f" The mapping would change {conversion.changed} rows "
                    f"and empty {conversion.emptied}."
                )
            if conversion.preview_token:
                text += f" To apply it, pass preview_token={conversion.preview_token}."
            return Outcome({"database_id": found.id, **extra}, text)
        found = await get_database(call.session, call.principal, found.id, Role.EDITOR)
    config = None if converting or args.config is None else args.config
    if args.name is not None or config is not None or args.on_page is not None:
        await service.update_property(
            call.session,
            call.principal,
            found,
            property_id,
            name=args.name,
            config=await _config(call, schema, current.type, config) if config else config,
            on_page=args.on_page,
        )
    if moving:
        before = _property_id(schema, args.move_before) if args.move_before else None
        await service.move_property(call.session, found, property_id, before)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        property_id=property_id,
    )
    outcome = await _property_outcome(
        call, found, property_id, "Restored" if args.undo_id else "Changed", extra
    )
    converted = extra.get("conversion")
    if converted is None:
        return outcome
    line = f"Converted: {converted['converted']} values kept, {converted['lost']} lost"
    if "changed" in converted:
        line += f", {converted['changed']} rows mapped, {converted['emptied']} emptied"
    if converted.get("undo_id"):
        line += f"; undo_id={converted['undo_id']} takes it back"
    return Outcome(outcome.data, f"{outcome.text}\n{line}.")


class PropertyTarget(Arguments):
    database_id: Id
    property: PropertyRef


@tool(
    "delete_property",
    PropertyTarget,
    target="database",
    writes=True,
    description=(
        "Delete a property of a database you can edit, and with it the values of every row. "
        "restore_property brings it back with its values for 30 days, then they are gone for "
        "good. Formulas, rollups and views stop using it meanwhile; the other side of a "
        "two-way relation becomes one-way, also after a restore."
    ),
)
async def delete_property(call: Call, args: PropertyTarget) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    property_id = _property_id(Schema(found.database.properties), args.property)
    prop = await service.delete_property(call.session, found, property_id)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        property_id=prop.id,
    )
    return await _property_outcome(call, found, prop.id, "Deleted")


@tool(
    "restore_property",
    PropertyTarget,
    target="database",
    writes=True,
    description=(
        "Bring back a property deleted in the last 30 days, with its values (get_database "
        "lists them as deleted_properties) and its saved view references. A relation comes back "
        "one-way."
    ),
)
async def restore_property(call: Call, args: PropertyTarget) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    property_id = _deleted_property_id(Schema(found.database.properties), args.property)
    prop = await service.restore_property(call.session, found, property_id)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database",
        target_id=found.id,
        property_id=prop.id,
    )
    return await _property_outcome(call, found, prop.id, "Restored")


# --- Views ------------------------------------------------------------------

VIEW_CONFIG_HELP = (
    "Only the keys given change. visible_properties: properties in display order, or null for "
    "all; filter: as in query_database (with this_page, one view embedded in the page of each "
    'client shows the rows of that client); sorts: [{"property", "direction"}]; group_by: a '
    "select, multi-select, status, person, relation, checkbox, number, text or date property "
    "(boards are grouped by it); group_dates_by: day, week, month (default) or year; "
    "group_order and hidden_groups: group keys; hide_empty_groups: true or false; "
    "show_empty_no_value: true or false (default false); "
    "row_limit: 10, 25 (default), 50, 100 or null for all rows in tables and lists; "
    "date_property: the date of calendars and timelines; place_property: the place that puts "
    "each row on a map; cover: what a gallery card shows "
    '("page_cover" for the cover of each row, "body" or a files property); card_size: small, '
    "medium or large; wrap_cells: true or false; property_widths: {property: pixels}; "
    "calculations: {property: function} as in calculate_database (replaces them all); "
    "subgroup_by: a second property that splits a board into lanes, or null; nest_by: the "
    "property with the parent of each row, a two-way relation of the database to itself, to show "
    "sub-items under their parent in a table, or null; "
    "frozen: a table keeps its columns up to this property in sight (null: the title only); "
    'colors: [{"property", "operator", "value", "color", "target"}], conditional colors that '
    "replace them all: rows that meet the condition take the color, whole (target null) or in "
    "the cell of the target property, and the first that matches wins; colors are gray, brown, "
    "orange, yellow, green, blue, purple, pink, red; "
    "chart: settings for the chart layout; "
    "default_template: the id of the row template that New starts from in this view, or null; "
    "locked: true keeps everyone from changing the layout and settings of the view, its rows "
    "stay editable. Unlock a view (locked: false) only when the person asks for it. "
    "Chart keys are type (bar, stacked, line, area, donut, number), axis, split (stacked), "
    "date_bucket (day, week, month), aggregation (count, sum, average, min, max), value "
    "(required except for count), show_values and show_legend. Properties by id or name. "
    "Axis and split take a select, multi-select, status, person, relation or date property; a "
    "row with several options contributes once to each option, so when counting rows, "
    "totals can exceed the row count."
)


def _view_config(config: Mapping[str, Any], schema: Schema) -> dict[str, Any]:
    """A view configuration with its properties named by id; the service checks it."""
    out = dict(config)
    for key in (
        "group_by",
        "date_property",
        "place_property",
        "cover",
        "frozen",
        "subgroup_by",
        "nest_by",
    ):
        if isinstance(out.get(key), str) and out[key] not in views.COVER_SOURCES:
            out[key] = _property_id(schema, out[key])
    if isinstance(out.get("visible_properties"), list):
        out["visible_properties"] = [_property_id(schema, p) for p in out["visible_properties"]]
    for key in ("property_widths", "calculations"):
        if isinstance(out.get(key), Mapping):
            out[key] = {_property_id(schema, k): v for k, v in out[key].items()}
    if isinstance(out.get("sorts"), list):
        out["sorts"] = [
            {**sort, "property": _property_id(schema, sort.get("property"))}
            if isinstance(sort, Mapping)
            else sort
            for sort in out["sorts"]
        ]
    if isinstance(out.get("chart"), Mapping):
        chart = dict(out["chart"])
        for key in ("axis", "split", "value", "comparison_date"):
            if isinstance(chart.get(key), str):
                chart[key] = _property_id(schema, chart[key])
        out["chart"] = chart
    if out.get("filter"):
        out["filter"] = _filter(out["filter"], schema)
    if isinstance(out.get("colors"), list):
        colors = []
        for rule in out["colors"]:
            if isinstance(rule, Mapping):
                leaf = {key: rule.get(key) for key in ("property", "operator", "value")}
                target = rule.get("target")
                rule = {
                    **rule,
                    **(_filter(leaf, schema) or {}),
                    "target": _property_id(schema, target) if isinstance(target, str) else None,
                }
            colors.append(rule)
        out["colors"] = colors
    return out


def _embed(view: DatabaseView) -> str:
    return content.database_uri(view.database_id, view.id)


async def _view_outcome(
    call: Call, found: DatabaseAccess, view: DatabaseView, verb: str
) -> Outcome:
    saved = await views.list_views(call.session, found.id)
    schema = Schema(found.database.properties)
    computer = Computer(call.session, Reader(call.principal))
    shown = await _view(view, schema, computer, found.page.project_id)
    listed = [await _view(v, schema, computer, found.page.project_id) for v in saved]
    _depend_on_related(call, computer, found.page.workspace_id)
    return Outcome(
        {
            "database_id": found.id,
            "schema_version": found.database.schema_version,
            "view": shown,
            "views": listed,
            **({} if view.page_id is None else {"embed": _embed(view)}),
        },
        "\n".join(
            [
                f"{verb} the view:",
                _view_line(shown, schema),
                *(
                    []
                    if view.page_id is None
                    else [f"Its embed in the page: [{view.name}]({_embed(view)})"]
                ),
                "Views of the database, the first opens by default:",
                *(_view_line(v, schema) for v in listed),
            ]
        ),
    )


ViewName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class CreateView(Arguments):
    database_id: Id
    name: ViewName
    layout: DatabaseViewLayout = DatabaseViewLayout.TABLE
    config: dict[str, Any] = Field(
        default_factory=dict, max_length=20, description=VIEW_CONFIG_HELP
    )
    page_id: Id | None = Field(
        default=None,
        description="Make a view that belongs to this page alone, for a block in it, instead of "
        "one of the database's own views: you must be able to edit the page and read the "
        "database.",
    )
    source_view_id: Id | None = Field(
        default=None,
        description="With page_id: start from this view of the database; config changes it.",
    )


@tool(
    "create_view",
    CreateView,
    target="database",
    writes=True,
    replay={"database_id": "page", "view": {"id": "part"}},
    description=(
        "Save a new view of a database you can edit, after the others: a table, board, "
        "list, calendar, gallery, timeline or chart with its own filter, sorts, grouping, visible "
        "properties and calculations. Everyone who opens the database sees it. The view "
        "includes a link a person can open in the browser. With page_id the view belongs to that "
        "page only: put it there right after with update_page, as a line of its own with the "
        "embed the answer gives, or it is removed."
    ),
)
async def create_view(call: Call, args: CreateView) -> Outcome:
    if args.source_view_id is not None and args.page_id is None:
        raise ToolError("request.invalid", "source_view_id goes with page_id")
    found = await get_database(
        call.session,
        call.principal,
        args.database_id,
        Role.EDITOR if args.page_id is None else Role.VIEWER,
    )
    schema = Schema(found.database.properties)
    source = (
        await views.get_view(call.session, found, args.source_view_id)
        if args.source_view_id is not None
        else None
    )
    view = await views.create_view(
        call.session,
        found,
        name=args.name,
        layout=args.layout,
        config=_view_config(args.config, schema),
        page_id=args.page_id,
        source=source,
        filter_revision=source.filter_revision if source is not None else None,
        schema_version=found.database.schema_version,
    )
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_view",
        target_id=view.id,
        database_id=str(found.id),
    )
    return await _view_outcome(call, found, view, "Created")


async def _view_to_change(
    call: Call, database_id: uuid.UUID, view_id: uuid.UUID
) -> tuple[DatabaseAccess, DatabaseView]:
    """A view and its database: one of the database's own for those who edit the database, one
    that belongs to a page for those who edit the page."""
    view = await call.session.get(DatabaseView, view_id)
    if view is None or view.page_id is None or view.database_id != database_id:
        found = await get_database(call.session, call.principal, database_id, Role.EDITOR)
        return found, await views.get_view(call.session, found, view_id)
    found = await get_database(call.session, call.principal, database_id)
    page = await pages.find_page(call.session, call.principal, view.page_id)
    if page is None:
        raise views.not_found("View")
    permissions.ensure_role(page.access, Role.EDITOR)
    return found, await views.get_view(call.session, found, view_id, owned=True)


class UpdateView(Arguments):
    database_id: Id
    view_id: Id
    name: ViewName | None = None
    layout: DatabaseViewLayout | None = None
    config: dict[str, Any] | None = Field(default=None, max_length=20, description=VIEW_CONFIG_HELP)
    filter_revision: int | None = Field(
        default=None, ge=0, strict=True, description="The revision the filter change is based on."
    )
    schema_version: int | None = Field(
        default=None,
        ge=0,
        strict=True,
        description="The schema version the filter change is based on.",
    )
    move_before_view_id: Id | None = Field(
        default=None,
        description="Place it before this view; before the first one makes it the default.",
    )
    hide_property: str | None = Field(
        default=None,
        max_length=255,
        description="A property (id or name) to hide in this view; the others stay as they are.",
    )
    show_property: str | None = Field(
        default=None,
        max_length=255,
        description="A property (id or name) to show again in this view, after the others.",
    )


@tool(
    "update_view",
    UpdateView,
    target="database",
    writes=True,
    description=(
        "Change a saved view of a database you can edit: its name, layout or configuration "
        "(only the keys you give change), or its place among the views; the first view is "
        "the one the database opens with. hide_property and show_property hide or show one "
        "property without listing all the visible ones. A locked view refuses changes to its "
        "layout and settings. The view of a page (create_view with page_id) is changed by those "
        "who edit the page. The view includes a link a person "
        "can open in the browser."
    ),
)
async def update_view(call: Call, args: UpdateView) -> Outcome:
    changes = args.model_dump(include={"name", "layout", "config"}, exclude_none=True)
    if args.hide_property is not None and args.show_property is not None:
        raise ToolError("request.invalid", "Give hide_property or show_property, not both")
    visibility = args.hide_property if args.hide_property is not None else args.show_property
    if not changes and args.move_before_view_id is None and visibility is None:
        raise ToolError("request.invalid", "Give something to change")
    found, view = await _view_to_change(call, args.database_id, args.view_id)
    if args.move_before_view_id is not None:
        if view.page_id is not None:
            raise ToolError("request.invalid", "The view of a page has no place among the others")
        await load_database(call.session, found.id, for_update=True)
    if "config" in changes:
        changes["config"] = _view_config(changes["config"], Schema(found.database.properties))
        changes["filter_revision"] = args.filter_revision
        changes["schema_version"] = args.schema_version
    if visibility is not None:
        changes["set_property_visibility"] = {
            "property_id": _property_id(Schema(found.database.properties), visibility),
            "visible": args.hide_property is None,
        }
    if changes:
        await views.update_view(call.session, found, view, changes)
    if args.move_before_view_id is not None:
        await views.move_view(call.session, found, view, args.move_before_view_id)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_view",
        target_id=view.id,
        database_id=str(found.id),
    )
    return await _view_outcome(call, found, view, "Changed")


class DeleteView(Arguments):
    database_id: Id
    view_id: Id


@tool(
    "delete_view",
    DeleteView,
    target="database",
    writes=True,
    description=(
        "Delete a saved view of a database you can edit; its rows stay. A database keeps at "
        "least one view. The response includes a browser link for each remaining view. "
        "restore_view brings it back."
    ),
)
async def delete_view(call: Call, args: DeleteView) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    view = await views.get_view(call.session, found, args.view_id)
    await views.delete_view(call.session, found, view)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_view",
        target_id=args.view_id,
        database_id=str(found.id),
    )
    remaining = await views.list_views(call.session, found.id)
    schema = Schema(found.database.properties)
    computer = Computer(call.session, Reader(call.principal))
    listed = [await _view(v, schema, computer, found.page.project_id) for v in remaining]
    return Outcome(
        {"database_id": found.id, "views": listed},
        "\n".join(["Deleted the view. Views left:", *(_view_line(v, schema) for v in listed)]),
    )


@tool(
    "restore_view",
    DeleteView,
    target="database",
    writes=True,
    description=(
        "Bring back a deleted view of a database you can edit, with its settings. get_database "
        "lists the deleted views."
    ),
)
async def restore_view(call: Call, args: DeleteView) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    view = await views.restore_view(call.session, found, args.view_id)
    await _audit_write(
        call,
        workspace_id=found.page.workspace_id,
        target_type="database_view",
        target_id=view.id,
        database_id=str(found.id),
    )
    return await _view_outcome(call, found, view, "Restored")


# --- Import -----------------------------------------------------------------

CSV_MAX_CHARS = 1_000_000


class ImportCsv(Arguments):
    database_id: Id
    csv: str = Field(
        min_length=1,
        max_length=CSV_MAX_CHARS,
        description=(
            f"The CSV text, with a header row (at most {csvio.IMPORT_ROW_LIMIT} rows and "
            f"{csvio.IMPORT_COLUMN_LIMIT} columns)."
        ),
    )
    mapping: dict[str, str | None] = Field(
        default_factory=dict,
        max_length=csvio.IMPORT_COLUMN_LIMIT,
        description=(
            "{column: property id or name, or null to skip it}. Other columns go to the "
            "property of the same name."
        ),
    )
    create_missing: bool = Field(
        default=False, description="Add a text property for each column that matches none."
    )
    dry_run: bool = Field(
        default=True, description="true (the default): only report what the import would do."
    )


@tool(
    "import_csv",
    ImportCsv,
    target="database",
    writes=True,
    replay={
        "database_id": "page",
        "row_ids": ["page"],
        "columns": [{"property_id": "part"}],
        "related_rows": [{"id": "page"}],
    },
    description=(
        "Add rows to a database you can edit from CSV text given here. With dry_run (the "
        "default) nothing is written: it reports how each column maps to a property and how "
        "many cells cannot be read. Run it again with dry_run false to create the rows; "
        "options missing from a select are added."
    ),
)
async def import_csv(call: Call, args: ImportCsv) -> Outcome:
    found = await get_database(call.session, call.principal, args.database_id, Role.EDITOR)
    schema = Schema(found.database.properties)
    mapping = {
        column: _property_id(schema, target) if target else None
        for column, target in args.mapping.items()
    }
    related: dict[uuid.UUID, int] = {}
    outcome = await csvio.import_csv(
        call.session,
        call.principal,
        found,
        csv_text=args.csv,
        mapping=mapping,
        create_missing=args.create_missing,
        dry_run=args.dry_run,
        related=related,
    )
    if outcome.applied:
        await _audit_write(
            call,
            workspace_id=found.page.workspace_id,
            target_type="database",
            target_id=found.id,
            rows=len(outcome.created),
        )
    columns = []
    for column in outcome.columns:
        entry = dict(column.__dict__)
        # A column of many different values could name thousands of options.
        entry["new_options_count"] = len(column.new_options)
        entry["new_options"] = column.new_options[:CLIP_ITEMS]
        columns.append(entry)
    lines = []
    for column in columns:
        where = column["property_name"] or column["name"]
        line = f"- {column['name']}: {column['action']}"
        if column["action"] != "skip":
            line += f" to {where} ({column['type']})"
        if column["invalid"]:
            line += f", {column['invalid']} cells cannot be read"
        if column["new_options"]:
            line += f", new options {', '.join(column['new_options'][:20])}"
        if column["reason"]:
            line += f" ({column['reason']})"
        lines.append(line)
    head = (
        f"Imported {len(outcome.created)} rows"
        + (f", {_created_ids(outcome.created)}" if outcome.created else ".")
        if outcome.applied
        else f"Nothing written yet: {outcome.rows} rows would be imported."
    )
    changed = await _related_rows(call, related, outcome.created)
    return Outcome(
        {
            "database_id": found.id,
            "applied": outcome.applied,
            "rows": outcome.rows,
            "created": len(outcome.created),
            "row_ids": outcome.created,
            "columns": columns,
            "related_rows": changed,
        },
        "\n".join([head, "Columns:", *lines]) + _related_line(changed),
    )
