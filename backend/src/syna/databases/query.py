"""Running a view: filters, sorts, groups and pagination, on the server.

Only rows the caller can read are ever matched, counted or grouped: every
statement starts from the readable rows of the database (``Reader.can_read``,
which is ``syna.permissions.content_visible``), so totals and group counts are
computed under the same predicate as the rows themselves.

Stored properties are filtered and sorted in SQL, on ``database_rows.values``
(see ``syna.databases.models`` for the storage choice). A stored value whose
JSON type does not fit its property reads as empty, as in Python
(``properties.fits``), instead of failing the statement. Formulas and rollups
are evaluated in Python over the readable rows of the database, at most
:data:`COMPUTED_ROW_LIMIT` of them: a filter on them becomes the set of
matching row ids and a sort the order of the row ids, both handed to SQL, so
pagination stays the same keyset pagination. A database with more readable
rows answers 422 to such a query.

Pagination is keyset-based: ``next_cursor`` holds the sort key of the last row
returned and the next page starts strictly after it, so rows inserted or
removed meanwhile neither repeat nor shift the following pages. Empty values
sort last in both directions; ties are broken by the manual order, then by id.
"""

import base64
import hmac
import itertools
import json
import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ARRAY,
    Boolean,
    ColumnElement,
    Date,
    DateTime,
    Double,
    Integer,
    Select,
    String,
    Text,
    Uuid,
    and_,
    case,
    cast,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import ScalarSelect

from syna.auth.models import User
from syna.change_history import stamp
from syna.databases import charts, formula, invited
from syna.databases.access import DatabaseAccess, Reader, not_found, readable_subpage
from syna.databases.compute import Computer, RowData, Used, _uuids, row_from, rows_select
from syna.databases.formula import FormulaError
from syna.databases.invited import INVITED
from syna.databases.models import (
    ROW_POSITION,
    Database,
    DatabaseRow,
    DatabaseView,
    DatabaseViewLayout,
)
from syna.databases.properties import (
    COLORS,
    COMPUTED,
    Property,
    PropertyType,
    Schema,
    invalid,
    is_empty,
    mention_key,
)
from syna.errors import ApiError
from syna.pages.models import Page, PageKind
from syna.pages.schemas import cover_of
from syna.permissions import Principal
from syna.storage.models import Attachment
from syna.workspaces import people
from syna.workspaces.models import Invite, Workspace
from syna.workspaces.settings import get_settings

T = PropertyType
COMPUTED_ROW_LIMIT = 2000
# Ids a reference condition looks for, read at once.
REFERENCE_BATCH = 10_000
MAX_FILTER_DEPTH = 3
MAX_FILTER_LEAVES = 50
MAX_SORTS = 10
MAX_LIMIT = 200

_TEXT_OPS = (
    "equals",
    "does_not_equal",
    "contains",
    "does_not_contain",
    "starts_with",
    "ends_with",
    "is_empty",
    "is_not_empty",
)
_NUMBER_OPS = (
    "equals",
    "does_not_equal",
    "greater_than",
    "less_than",
    "greater_than_or_equal_to",
    "less_than_or_equal_to",
    "is_empty",
    "is_not_empty",
)
_OPTION_OPS = ("equals", "does_not_equal", "is_any_of", "is_none_of", "is_empty", "is_not_empty")
_LIST_OPS = ("contains", "does_not_contain", "is_empty", "is_not_empty")
_DATE_OPS = (
    "equals",
    "before",
    "after",
    "on_or_before",
    "on_or_after",
    "between",
    "overlaps",
    "is_within",
    "is_empty",
    "is_not_empty",
)
_COMPUTED_OPS = (
    "equals",
    "does_not_equal",
    "contains",
    "does_not_contain",
    "greater_than",
    "less_than",
    "greater_than_or_equal_to",
    "less_than_or_equal_to",
    "before",
    "after",
    "on_or_before",
    "on_or_after",
    "is_empty",
    "is_not_empty",
)
OPERATORS: dict[PropertyType, tuple[str, ...]] = {
    T.TITLE: _TEXT_OPS,
    T.TEXT: _TEXT_OPS,
    T.URL: _TEXT_OPS,
    T.EMAIL: _TEXT_OPS,
    T.PHONE: _TEXT_OPS,
    T.PLACE: _TEXT_OPS,
    T.NUMBER: _NUMBER_OPS,
    T.UNIQUE_ID: _NUMBER_OPS,
    T.SELECT: _OPTION_OPS,
    T.STATUS: _OPTION_OPS,
    T.MULTI_SELECT: _LIST_OPS,
    T.PERSON: _LIST_OPS,
    T.RELATION: _LIST_OPS,
    T.PAGE: _LIST_OPS,
    T.MENTION: _LIST_OPS,
    T.FILES: ("is_empty", "is_not_empty"),
    T.DATE: _DATE_OPS,
    T.CREATED_TIME: _DATE_OPS,
    T.LAST_EDITED_TIME: _DATE_OPS,
    T.CHECKBOX: ("equals", "does_not_equal"),
    T.CREATED_BY: ("equals", "does_not_equal"),
    T.LAST_EDITED_BY: ("equals", "does_not_equal"),
    T.FORMULA: _COMPUTED_OPS,
    T.ROLLUP: _COMPUTED_OPS,
    T.SUB_PAGES: ("is_not_empty", "is_empty"),
    T.PULL_REQUESTS: (),
    T.BUTTON: (),
}
NOT_SORTABLE = frozenset({T.RELATION, T.FILES, T.PAGE, T.MENTION, T.PULL_REQUESTS})
GROUPABLE = frozenset(
    {
        T.SELECT,
        T.STATUS,
        T.MULTI_SELECT,
        T.PERSON,
        T.RELATION,
        T.CHECKBOX,
        T.NUMBER,
        T.TEXT,
        T.DATE,
        T.CREATED_TIME,
        T.LAST_EDITED_TIME,
    }
)
# Their groups are the values the rows have, not a list kept by the property.
_BY_VALUE = frozenset({T.CHECKBOX, T.NUMBER, T.TEXT, T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
_DATED = frozenset({T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
# The dates of one group: the keys are 2026, 2026-12, 2026-12-21 (a day, or the Monday of a week).
GROUP_DATES_BY = ("day", "week", "month", "year")
# Longer texts are grouped by how they begin.
GROUP_TEXT = 64
RELATIVE_DATES = {
    "today": timedelta(0),
    "tomorrow": timedelta(days=1),
    "yesterday": timedelta(days=-1),
    "one_week_ago": timedelta(weeks=-1),
    "one_week_from_now": timedelta(weeks=1),
    "one_month_ago": timedelta(days=-30),
    "one_month_from_now": timedelta(days=30),
}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_PERIOD = re.compile(r"(this|last|next)_(week|month|year)|(past|next)_([1-9]\d{0,3})_days")


# --- Filters ----------------------------------------------------------------

# The operand of a relation condition that stands for the page a view is shown in: one view
# of the tasks shows, in the page of each client, the tasks of that client.
THIS_PAGE = "this_page"


def _day(value: Any) -> str:
    if isinstance(value, str) and (value in RELATIVE_DATES or _DAY.fullmatch(value)):
        if value not in RELATIVE_DATES:
            try:
                date.fromisoformat(value)
            except ValueError as error:
                raise invalid("Dates in filters are YYYY-MM-DD or a relative date") from error
        return value
    raise invalid(f"Dates in filters are YYYY-MM-DD or one of {', '.join(RELATIVE_DATES)}")


def period_days(value: str, today: date) -> tuple[date, date]:
    """The first and last day of ``this_week``, ``last_month``, ``next_year``, ``past_30_days``
    or ``next_7_days``. Weeks begin on Monday; a run of days includes today."""
    match = _PERIOD.fullmatch(value)
    assert match is not None
    which, unit, side, count = match.groups()
    if side:
        span = timedelta(days=int(count) - 1)
        return (today - span, today) if side == "past" else (today, today + span)
    step = {"last": -1, "this": 0, "next": 1}[which]
    if unit == "week":
        first = today - timedelta(days=today.weekday()) + timedelta(weeks=step)
        return first, first + timedelta(days=6)
    if unit == "year":
        return date(today.year + step, 1, 1), date(today.year + step, 12, 31)
    months = today.year * 12 + today.month - 1 + step
    first, after = (date(n // 12, n % 12 + 1, 1) for n in (months, months + 1))
    return first, after - timedelta(days=1)


def _uuid_text(value: Any, what: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as error:
        raise invalid(f"Expected the id of {what}") from error


def _option_value(prop: Property, value: Any) -> str:
    if not isinstance(value, str):
        raise invalid(f"{prop.name}: expected an option")
    if prop.option(value):
        return value
    for option in prop.options:
        if option["name"].casefold() == value.strip().casefold():
            return option["id"]
    raise invalid(f"{prop.name}: unknown option {value!r}")


def _filter_value(prop: Property, operator: str, value: Any) -> Any:
    kind = prop.type
    if operator in ("is_empty", "is_not_empty"):
        return None
    if kind in (T.TITLE, T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE):
        if not isinstance(value, str) or len(value) > 1000:
            raise invalid(f"{prop.name}: expected text")
        return value
    if kind in (T.NUMBER, T.UNIQUE_ID):
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise invalid(f"{prop.name}: expected a number")
        return value
    if kind in (T.SELECT, T.STATUS):
        if operator in ("is_any_of", "is_none_of"):
            if not isinstance(value, list) or len(value) > 200:
                raise invalid(f"{prop.name}: expected a list of options")
            return [_option_value(prop, item) for item in value]
        return _option_value(prop, value)
    if kind is T.MULTI_SELECT:
        return _option_value(prop, value)
    if kind in (T.PERSON, T.CREATED_BY, T.LAST_EDITED_BY):
        return "me" if value == "me" else _uuid_text(value, "a person")
    if kind is T.RELATION:
        return THIS_PAGE if value == THIS_PAGE else _uuid_text(value, "a row")
    if kind is T.PAGE:
        return _uuid_text(value, "a page")
    if kind is T.MENTION:
        if value in ("me", "@me"):
            return "@me"
        if (key := mention_key(value) if isinstance(value, str) else None) is None:
            raise invalid(f"{prop.name}: expected a mention")
        return key
    if kind is T.CHECKBOX:
        if not isinstance(value, bool):
            raise invalid(f"{prop.name}: expected true or false")
        return value
    if kind in (T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME):
        if operator in ("between", "overlaps"):
            if not isinstance(value, list) or len(value) != 2:
                raise invalid(f"{prop.name}: expected two dates")
            return [_day(value[0]), _day(value[1])]
        if operator == "is_within":
            if not isinstance(value, str) or not _PERIOD.fullmatch(value):
                raise invalid(
                    f"{prop.name}: expected a period: this_week, last_month, next_year, "
                    "past_30_days, next_7_days"
                )
            return value
        return _day(value)
    if isinstance(value, bool | int | float | str) and not (
        isinstance(value, str) and len(value) > 1000
    ):
        return value
    raise invalid(f"{prop.name}: expected text, a number, a date or true/false")


REFERENCE_OPERANDS = {T.RELATION: "row", T.PAGE: "page", T.MENTION: "page"}


def has_reference_operand(leaf: Mapping[str, Any]) -> bool:
    """Whether the operand could have been written for a page or relation property."""
    return leaf.get("operator") in ("contains", "does_not_contain") and bool(
        _uuids([leaf.get("value")])
    )


def rollup_condition_fits(prop: Property, leaf: Mapping[str, Any]) -> bool:
    """Whether the saved operand still has its original meaning for this property."""
    operator, value = leaf["operator"], leaf.get("value")
    if leaf.get("needs_repair") or operator not in OPERATORS[prop.type]:
        return False
    if has_reference_operand(leaf):
        reference = REFERENCE_OPERANDS.get(prop.type, "literal")
        # A legacy UUID on a convertible literal property might predate a type change.
        # The title property always keeps its type.
        original = leaf.get(
            "reference", reference if prop.type in (*REFERENCE_OPERANDS, T.TITLE) else None
        )
        if original != reference:
            return False
    try:
        return _filter_value(prop, operator, value) == value
    except ApiError:
        return False


def clean_filter(
    node: Any,
    schema: Schema,
    *,
    previous: Mapping[str, Any] | None = None,
    include_deleted: bool = False,
    hidden_markers: Sequence[Mapping[str, Any]] = (),
    record_references: bool = False,
) -> dict[str, Any]:
    """A filter tree, checked against the schema.

    ``{"and": [...]}`` and ``{"or": [...]}`` nest up to three levels; a leaf is
    ``{"property": id, "operator": ..., "value": ...}``.
    An unchanged condition awaiting repair can carry over from the previous view filter.
    """
    leaves = 0
    markers = list(hidden_markers)
    repairs = [
        leaf
        for leaf in _leaves(previous)
        if leaf.get("needs_repair") is True and leaf not in markers
    ]

    def walk(current: Any, depth: int) -> dict[str, Any]:
        nonlocal leaves
        if not isinstance(current, Mapping):
            raise invalid("A filter is an object")
        groups = [key for key in ("and", "or") if key in current]
        if groups:
            if len(current) != 1 or not isinstance(current[groups[0]], list):
                raise invalid('A filter group is {"and": [...]} or {"or": [...]}')
            if depth >= MAX_FILTER_DEPTH:
                raise invalid(f"Filter groups nest at most {MAX_FILTER_DEPTH} levels")
            return {groups[0]: [walk(child, depth + 1) for child in current[groups[0]]]}
        leaves += 1
        if leaves > MAX_FILTER_LEAVES:
            raise invalid(f"A filter has at most {MAX_FILTER_LEAVES} conditions")
        if current.get("value") in HIDDEN_OPERANDS:
            for index, marker in enumerate(markers):
                # Older clients omit the server's reference tag when saving the marker.
                candidate = current
                if "reference" in marker and "reference" not in current:
                    candidate = {**current, "reference": marker["reference"]}
                if candidate == marker:
                    return dict(markers.pop(index))
        if current.get("needs_repair") is True:
            if current in repairs:
                return dict(current)
            raise invalid("A filter condition awaiting repair must come from the saved view")
        prop = schema.get(str(current.get("property")), deleted=include_deleted)
        if prop is None:
            raise invalid("A filter refers to an unknown property")
        operator = current.get("operator")
        if operator not in OPERATORS[prop.type]:
            raise invalid(f"{prop.name}: operators are {', '.join(OPERATORS[prop.type])}")
        leaf = {
            "property": prop.id,
            "operator": operator,
            "value": _filter_value(prop, operator, current.get("value")),
        }

        if record_references and has_reference_operand(leaf):
            leaf["reference"] = REFERENCE_OPERANDS.get(prop.type, "literal")
        return leaf

    return walk(node, 0)


# What a filter of a view shows in place of a related row, or a page of a page property, the
# reader cannot read (``syna.databases.views.visible_filter``).
HIDDEN_ROW = "(hidden row)"
HIDDEN_PAGE = "(hidden page)"
HIDDEN_OPERANDS = (HIDDEN_ROW, HIDDEN_PAGE)


def _shows_hidden(node: Any) -> bool:
    """Whether a filter holds a condition as a view shows it with its operand hidden."""
    if not isinstance(node, Mapping):
        return False
    for join in ("and", "or"):
        if join in node:
            children = node[join]
            return isinstance(children, list) and any(_shows_hidden(child) for child in children)
    return node.get("value") in HIDDEN_OPERANDS


def usable_filter(node: Mapping[str, Any] | None, schema: Schema) -> dict[str, Any] | None:
    """Drop obsolete conditions and groups left empty by them before evaluating a view."""
    if not node:
        return None
    for join in ("and", "or"):
        if join in node:
            children = [
                child for item in node[join] if (child := usable_filter(item, schema)) is not None
            ]
            return {join: children} if children else None
    try:
        return clean_filter(node, schema)
    except ApiError:
        return None


def clean_sorts(
    sorts: Any, schema: Schema, *, include_deleted: bool = False
) -> list[dict[str, str]]:
    if not isinstance(sorts, list) or len(sorts) > MAX_SORTS:
        raise invalid(f"Sorts are a list of at most {MAX_SORTS}")
    cleaned = []
    for item in sorts:
        if not isinstance(item, Mapping):
            raise invalid("A sort is {property, direction}")
        prop = schema.get(str(item.get("property")), deleted=include_deleted)
        if prop is None:
            raise invalid("A sort refers to an unknown property")
        if prop.type in NOT_SORTABLE:
            raise invalid(f"{prop.name} cannot be sorted")
        direction = item.get("direction", "ascending")
        if direction not in ("ascending", "descending"):
            raise invalid("Sort directions are ascending and descending")
        cleaned.append({"property": prop.id, "direction": direction})
    return cleaned


# A color never says what its reader could not see: conditions on related rows and pages only
# ask whether there are any.
_COLOR_REFERENCES = frozenset({T.RELATION, T.PAGE, T.MENTION, T.ROLLUP})
MAX_COLORS = 20


def clean_colors(rules: Any, schema: Schema) -> list[dict[str, Any]]:
    """The colors of a view: a condition each, the color it gives and where (``target``: the
    cell of a property, or null for the whole row)."""
    if not isinstance(rules, list) or len(rules) > MAX_COLORS:
        raise invalid(f"colors is a list of at most {MAX_COLORS} conditions")
    cleaned = []
    for rule in rules:
        if not isinstance(rule, Mapping) or "and" in rule or "or" in rule:
            raise invalid("A color is {property, operator, value, color, target}")
        leaf = clean_filter(
            {key: rule.get(key) for key in ("property", "operator", "value")}, schema
        )
        prop = schema.require(leaf["property"])
        if prop.type in _COLOR_REFERENCES and leaf["operator"] not in ("is_empty", "is_not_empty"):
            raise invalid(f"{prop.name}: colors can only ask whether it is empty")
        if rule.get("color") not in COLORS or rule["color"] == "default":
            raise invalid(f"Colors are {', '.join(COLORS[1:])}")
        target = rule.get("target")
        if target is not None and schema.get(str(target)) is None:
            raise invalid("The target of a color is a property, or null for the whole row")
        cleaned.append({**leaf, "color": rule["color"], "target": target})
    return cleaned


async def _colors_of(
    session: AsyncSession, compiled: "Plan", ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[str, str]]:
    """The colors of some rows: ``{"row": color}`` for all of a row, by property for cells."""
    rules = []
    for rule in compiled.config.get("colors") or []:
        try:
            # One whose property changed meanwhile colors nothing until it is written again.
            rules.extend(clean_colors([rule], compiled.schema))
        except ApiError:
            continue
    if not rules or not ids:
        return {}
    rows = compiled.matching.where(Page.id.in_(ids))
    ctx = replace(compiled.ctx)
    ctx.computed, _ = await _computed_inputs(
        session, compiled.computer, rows, compiled.schema, rules, [], ctx.today
    )
    conditions = [_leaf(rule, ctx).label(f"c{i}") for i, rule in enumerate(rules)]
    found: dict[uuid.UUID, dict[str, str]] = {}
    for record in await session.execute(rows.with_only_columns(Page.id, *conditions)):
        colors: dict[str, str] = {}
        for rule, met in zip(rules, record[1:], strict=True):
            if met:
                colors.setdefault(rule["target"] or "row", rule["color"])
        if colors:
            found[record[0]] = colors
    return found


def _leaves(node: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    if not node:
        return []
    if "and" in node or "or" in node:
        return [leaf for child in node.get("and", node.get("or", [])) for leaf in _leaves(child)]
    return [node]


def _stands_for_page(leaf: Mapping[str, Any], schema: Schema) -> bool:
    """Whether a condition looks for the page the view is shown in: one on a relation, or on a
    rollup that lists a relation of the related rows (the company of the job of a decision)."""
    if leaf.get("value") != THIS_PAGE:
        return False
    prop = schema.get(str(leaf.get("property")))
    return prop is not None and (prop.type is T.RELATION or _relayed(prop, schema) is not None)


def _relayed(prop: Property, schema: Schema) -> tuple[Property, uuid.UUID, str] | None:
    """For a rollup that lists everything a property of the related rows holds: the relation it
    follows, the related database and that property, which must be a relation too."""
    config = prop.config
    if (
        prop.type is not T.ROLLUP
        or config.get("function") not in ("show_original", "show_unique")
        or config.get("filter")
    ):
        return None
    relation = schema.get(str(config.get("relation_property_id")))
    if relation is None or relation.type is not T.RELATION:
        return None
    try:
        database_id = uuid.UUID(str(relation.config.get("database_id")))
    except ValueError:
        return None
    return relation, database_id, str(config.get("target_property_id"))


def refuse_this_page(node: Mapping[str, Any] | None) -> None:
    """For filters that are never shown in a page, such as those of rollups and automations."""
    if any(leaf.get("value") == THIS_PAGE for leaf in _leaves(node)):
        raise invalid("Only the filter of a view can refer to the page it is shown in")


async def _on_page(
    node: Mapping[str, Any], page_id: uuid.UUID, schema: Schema, computer: Computer
) -> dict[str, Any]:
    """The filter with :data:`THIS_PAGE` replaced by the page, then checked for the reader like
    any row a filter names. A condition on a rollup becomes one on the relation it follows,
    naming the related rows that hold the page."""
    for join in ("and", "or"):
        if join in node:
            return {
                join: [await _on_page(child, page_id, schema, computer) for child in node[join]]
            }
    if not _stands_for_page(node, schema):
        return dict(node)
    prop = schema.require(node["property"])
    if prop.type is T.RELATION:
        return {**node, "value": str(page_id)}
    relayed = _relayed(prop, schema)
    assert relayed is not None
    relation, database_id, target_id = relayed
    if node["operator"] in ("is_empty", "is_not_empty"):
        return dict(node)
    excludes = str(node["operator"]).startswith("does_not")
    holders: list[uuid.UUID] = []
    target = (await computer.schema(database_id)).get(target_id)
    await computer.load_rows([page_id])
    page = computer.rows.get(page_id)
    if target is not None and target.type is T.RELATION and isinstance(page, RowData):
        computer.consume(page)
        holders = list(
            await computer.session.scalars(
                select(DatabaseRow.id)
                .join(Page, Page.id == DatabaseRow.id)
                .where(
                    Page.parent_id == database_id,
                    Page.trashed_at.is_(None),
                    computer.reader.page_visible(
                        Page.id, Page.project_id, Page.level_rank, Page.audience_id
                    ),
                    DatabaseRow.values.contains({target.id: [str(page_id)]}),
                )
                .order_by(DatabaseRow.id)
            )
        )
    leaves = [
        {
            "property": relation.id,
            "operator": "does_not_contain" if excludes else "contains",
            "value": str(row_id),
        }
        # With nothing that holds the page, a condition no row meets (or, negated, every row).
        for row_id in holders or [uuid.UUID(int=0)]
    ]
    return {"and" if excludes else "or": leaves}


def _leaf_key(leaf: Mapping[str, Any]) -> str:
    return json.dumps(leaf, sort_keys=True, default=str)


def _resolve_day(value: str, today: date) -> date:
    if value in RELATIVE_DATES:
        return today + RELATIVE_DATES[value]
    return date.fromisoformat(value)


@dataclass
class _Context:
    database_id: uuid.UUID
    schema: Schema
    reader: Reader
    user_id: uuid.UUID | None
    today: date
    zone: tzinfo = UTC
    computed: dict[str, set[uuid.UUID]] = field(default_factory=dict)
    readable_targets: set[str] = field(default_factory=set)
    # The people whose names may be compared; None: everybody.
    known: set[uuid.UUID] | None = None


def _workspace_of(database_id: uuid.UUID) -> ScalarSelect[uuid.UUID]:
    place = aliased(Page)
    return select(place.workspace_id).where(place.id == database_id).scalar_subquery()


def _bool(expression: ColumnElement[Any]) -> ColumnElement[bool]:
    return func.coalesce(expression, false())


def _of_type(prop: Property, json_type: str) -> ColumnElement[Any]:
    """The stored value as text when its JSON type is ``json_type``, else null."""
    stored = DatabaseRow.values[prop.id]
    return case((func.jsonb_typeof(stored) == json_type, stored.astext))


def _number(prop: Property) -> ColumnElement[Any]:
    return cast(_of_type(prop, "number"), Double())


def _checked(prop: Property) -> ColumnElement[bool]:
    return func.coalesce(cast(_of_type(prop, "boolean"), Boolean()), false())


def _list(prop: Property) -> ColumnElement[Any]:
    """The stored list, or an empty one."""
    stored = DatabaseRow.values[prop.id]
    return case((func.jsonb_typeof(stored) == "array", stored), else_=literal([], JSONB))


def _like(value: str, pattern: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return pattern.replace("x", escaped, 1)


def _references(prop: Property, ctx: _Context, *, files: bool) -> ColumnElement[bool]:
    """Whether a relation, page or files cell points to something the reader can read."""
    items = func.jsonb_array_elements_text(_list(prop)).table_valued("value")
    if files:
        target = Attachment
        condition = and_(
            cast(Attachment.id, Text) == items.c.value,
            Attachment.trashed_at.is_(None),
            ctx.reader.file_visible(
                Attachment.id, Attachment.project_id, Attachment.level_rank, Attachment.audience_id
            ),
        )
    else:
        target = Page.__table__.alias("target")
        condition = and_(
            cast(target.c.id, Text) == items.c.value,
            target.c.trashed_at.is_(None),
            ctx.reader.page_visible(
                target.c.id, target.c.project_id, target.c.level_rank, target.c.audience_id
            ),
            # A page cell names standalone pages of the project of its row.
            and_(target.c.kind == PageKind.DOC, target.c.project_id == Page.project_id)
            if prop.type is T.PAGE
            else true(),
        )
    return exists(select(1).select_from(items).join(target, condition))


def _names_no_page(prop: Property) -> ColumnElement[bool]:
    """Whether a cell of mentions holds a person or a day."""
    items = func.jsonb_array_elements_text(_list(prop)).table_valued("value")
    return exists(
        select(1).select_from(items).where(items.c.value.op("~")(r"^(@|\d{4}-\d{2}-\d{2}$)"))
    )


def _date_leaf(prop: Property, operator: str, value: Any, ctx: _Context) -> ColumnElement[bool]:
    def midnight(day: date) -> datetime:
        return datetime(day.year, day.month, day.day, tzinfo=ctx.zone).astimezone(UTC)

    if prop.type is T.DATE:
        start: ColumnElement[Any] = DatabaseRow.values[(prop.id, "start")].astext
        end: ColumnElement[Any] = func.coalesce(DatabaseRow.values[(prop.id, "end")].astext, start)

        def bound(day: date) -> Any:
            # A day is compared as written; an instant, stored in UTC, with the midnight of
            # the workspace.
            return case(
                (func.length(start) == 10, day.isoformat()),
                else_=midnight(day).strftime("%Y-%m-%dT%H:%M:%S"),
            )

    else:
        start = end = Page.created_at if prop.type is T.CREATED_TIME else Page.updated_at
        bound = midnight

    if operator == "is_empty":
        return start.is_(None)
    if operator == "is_not_empty":
        return start.is_not(None)
    if operator == "is_within":
        first, last = period_days(value, ctx.today)
        return _bool(and_(start >= bound(first), start < bound(last + timedelta(days=1))))
    if operator in ("between", "overlaps"):
        low = bound(_resolve_day(value[0], ctx.today))
        high = bound(_resolve_day(value[1], ctx.today) + timedelta(days=1))
        if operator == "between":
            return _bool(and_(start >= low, start < high))
        return _bool(and_(start < high, end >= low))
    day = _resolve_day(value, ctx.today)
    low, high = bound(day), bound(day + timedelta(days=1))
    return _bool(
        {
            "equals": and_(start >= low, start < high),
            "before": start < low,
            "after": start >= high,
            "on_or_before": start < high,
            "on_or_after": start >= low,
        }[operator]
    )


def _subpages(reader: Reader, column: Any) -> Select:
    child = aliased(Page)
    return (
        select(column)
        .select_from(child)
        .where(
            child.project_id == Page.project_id,
            child.parent_id == Page.id,
            readable_subpage(reader, child),
        )
        .correlate(Page)
    )


def _leaf(leaf: Mapping[str, Any], ctx: _Context) -> ColumnElement[bool]:
    prop = ctx.schema.require(leaf["property"])
    operator, value = leaf["operator"], leaf.get("value")
    kind = prop.type
    stored = DatabaseRow.values[prop.id]
    if kind in COMPUTED:
        ids = ctx.computed.get(_leaf_key(leaf), set())
        return Page.id.in_(ids) if ids else false()
    if kind is T.SUB_PAGES:
        has_children = _subpages(ctx.reader, 1).exists()
        return not_(has_children) if operator == "is_empty" else has_children
    if kind in (T.TITLE, T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE):
        column = Page.title if kind is T.TITLE else stored.astext
        empty = or_(column.is_(None), column == "")
        if operator in ("is_empty", "is_not_empty"):
            return empty if operator == "is_empty" else not_(_bool(empty))
        positive = {
            "equals": func.lower(column) == value.lower(),
            "does_not_equal": func.lower(column) == value.lower(),
            "contains": column.ilike(_like(value, "%x%"), escape="\\"),
            "does_not_contain": column.ilike(_like(value, "%x%"), escape="\\"),
            "starts_with": column.ilike(_like(value, "x%"), escape="\\"),
            "ends_with": column.ilike(_like(value, "%x"), escape="\\"),
        }[operator]
        return not_(_bool(positive)) if operator.startswith("does_not") else _bool(positive)
    if kind in (T.NUMBER, T.UNIQUE_ID):
        number = DatabaseRow.number if kind is T.UNIQUE_ID else _number(prop)
        if operator == "is_empty":
            return number.is_(None)
        if operator == "is_not_empty":
            return number.is_not(None)
        if operator == "does_not_equal":
            return or_(number.is_(None), number != value)
        return _bool(
            {
                "equals": number == value,
                "greater_than": number > value,
                "less_than": number < value,
                "greater_than_or_equal_to": number >= value,
                "less_than_or_equal_to": number <= value,
            }[operator]
        )
    if kind in (T.SELECT, T.STATUS):
        option = stored.astext
        if operator == "is_empty":
            return option.is_(None)
        if operator == "is_not_empty":
            return option.is_not(None)
        # Containment, which the index on the values answers.
        if operator == "equals":
            return _bool(DatabaseRow.values.contains({prop.id: value}))
        if operator == "does_not_equal":
            return or_(option.is_(None), option != value)
        if operator == "is_any_of":
            found = [DatabaseRow.values.contains({prop.id: item}) for item in value]
            return _bool(or_(*found)) if found else false()
        return or_(option.is_(None), option.not_in(value)) if value else true()
    if kind is T.CHECKBOX:
        checked = _checked(prop)
        return checked == value if operator == "equals" else checked != value
    if kind in (T.CREATED_BY, T.LAST_EDITED_BY):
        column = Page.created_by_id if kind is T.CREATED_BY else Page.updated_by_id
        target = ctx.user_id if value == "me" else uuid.UUID(value)
        if target is None:
            return false() if operator == "equals" else true()
        if operator == "equals":
            return _bool(column == target)
        return or_(column.is_(None), column != target)
    if kind in (T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME):
        return _date_leaf(prop, operator, value, ctx)
    if kind in (T.RELATION, T.FILES, T.PAGE, T.MENTION):
        if operator in ("is_empty", "is_not_empty"):
            present = _references(prop, ctx, files=kind is T.FILES)
            if kind is T.MENTION:
                # People and days are for every reader.
                present = or_(present, _names_no_page(prop))
            return present if operator == "is_not_empty" else not_(present)
        if value == "@me":
            value = f"@{ctx.user_id}"
        # Only a readable row or page can be looked for: anything else matches nothing.
        contains = (
            _bool(DatabaseRow.values.contains({prop.id: [value]}))
            if value in ctx.readable_targets
            else false()
        )
        return contains if operator == "contains" else not_(contains)
    # Multi-select and people.
    if operator in ("is_empty", "is_not_empty"):
        empty = func.jsonb_array_length(_list(prop)) == 0
        return empty if operator == "is_empty" else not_(empty)
    item = str(ctx.user_id) if value == "me" else value
    contains = _bool(DatabaseRow.values.contains({prop.id: [item]}))
    return contains if operator == "contains" else not_(contains)


def compile_filter(node: Mapping[str, Any] | None, ctx: _Context) -> ColumnElement[bool]:
    if not node:
        return true()
    if "and" in node:
        return and_(true(), *(compile_filter(child, ctx) for child in node["and"]))
    if "or" in node:
        children = node["or"]
        return or_(*(compile_filter(child, ctx) for child in children)) if children else true()
    return _leaf(node, ctx)


# --- Computed values in Python ----------------------------------------------


def _as_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC).date()
    if isinstance(value, date):
        return value
    return None


def _equal(item: Any, target: Any) -> bool:
    if isinstance(item, str) and isinstance(target, str):
        return item.casefold() == target.casefold()
    if isinstance(item, bool) or isinstance(target, bool):
        return item is target
    if isinstance(item, int | float) and isinstance(target, int | float):
        return float(item) == float(target)
    return False


def matches(operator: str, value: Any, target: Any, today: date) -> bool:
    """A filter condition on a formula or rollup value, as evaluated in Python."""
    if operator == "is_empty":
        return is_empty(value)
    if operator == "is_not_empty":
        return not is_empty(value)
    if operator in _NEGATIONS:
        return not matches(_NEGATIONS[operator], value, target, today)
    if value is None:
        return False
    day = _as_day(value)
    if (
        day is not None
        and isinstance(target, str)
        and (target in RELATIVE_DATES or _DAY.fullmatch(target))
    ):
        try:
            target_day = _resolve_day(target, today)
        except ValueError:
            return False
        return {
            "equals": day == target_day,
            "before": day < target_day,
            "after": day > target_day,
            "on_or_before": day <= target_day,
            "on_or_after": day >= target_day,
            "less_than": day < target_day,
            "greater_than": day > target_day,
            "less_than_or_equal_to": day <= target_day,
            "greater_than_or_equal_to": day >= target_day,
        }.get(operator, False)
    if operator == "equals":
        return (
            any(_equal(item, target) for item in value)
            if isinstance(value, list)
            else _equal(value, target)
        )
    if (
        operator in ("starts_with", "ends_with")
        and isinstance(value, str)
        and isinstance(target, str)
    ):
        text = value.casefold()
        return (
            text.startswith(target.casefold())
            if operator == "starts_with"
            else text.endswith(target.casefold())
        )
    if operator == "contains":
        if isinstance(value, list):
            return any(_equal(item, target) for item in value)
        return isinstance(value, str) and str(target).casefold() in value.casefold()
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    if isinstance(target, bool) or not isinstance(target, int | float):
        return False
    return {
        "greater_than": value > target,
        "less_than": value < target,
        "greater_than_or_equal_to": value >= target,
        "less_than_or_equal_to": value <= target,
    }.get(operator, False)


_NEGATIONS = {"does_not_equal": "equals", "does_not_contain": "contains"}
_TYPE_RANK = {"number": 0, "text": 1, "date": 2, "boolean": 3, "list": 4}


def _sort_value(value: Any) -> tuple[int, Any]:
    name = formula.type_name(value)
    if name == "text":
        return 1, value.casefold()
    if name == "date":
        return 2, formula.as_datetime(value)
    if name == "list":
        return 4, formula.format_value(value).casefold()
    return _TYPE_RANK[name], value


async def _computed_inputs(
    session: AsyncSession,
    computer: Computer,
    base: Select,
    schema: Schema,
    leaves: Sequence[Mapping[str, Any]],
    sorts: Sequence[Mapping[str, str]],
    today: date,
) -> tuple[dict[str, set[uuid.UUID]], dict[str, list[uuid.UUID]]]:
    """Evaluate the formula and rollup conditions and sorts over the readable rows."""
    computed_leaves = [
        leaf
        for leaf in leaves
        if (prop := schema.get(leaf["property"])) is not None and prop.type in COMPUTED
    ]
    computed_sorts = [
        sort
        for sort in sorts
        if (prop := schema.get(sort["property"])) is not None and prop.type in COMPUTED
    ]
    if not computed_leaves and not computed_sorts:
        return {}, {}
    records = (await session.execute(base.limit(COMPUTED_ROW_LIMIT + 1))).all()
    if len(records) > COMPUTED_ROW_LIMIT:
        raise invalid(
            f"Filters and sorts on formulas and rollups work on databases of up to "
            f"{COMPUTED_ROW_LIMIT} rows: filter on other properties instead"
        )
    rows = [row_from(record) for record in records]
    computer.remember(rows)
    await computer.prepare(rows, schema)

    async def value(row: RowData, prop: Property) -> Any:
        try:
            return await computer.value(row, schema, prop)
        except FormulaError:
            return None

    sets: dict[str, set[uuid.UUID]] = {}
    for leaf in computed_leaves:
        prop = schema.require(leaf["property"])
        matching = set()
        for row in rows:
            if matches(leaf["operator"], await value(row, prop), leaf.get("value"), today):
                matching.add(row.id)
        sets[_leaf_key(leaf)] = matching
    orders: dict[str, list[uuid.UUID]] = {}
    for sort in computed_sorts:
        prop = schema.require(sort["property"])
        present, empty = [], []
        for row in rows:
            result = await value(row, prop)
            if is_empty(result):
                empty.append((None, row.id))
            else:
                present.append((_sort_value(result), row.id))
        present.sort(key=lambda pair: pair[0], reverse=sort["direction"] == "descending")
        orders[sort["property"]] = [row_id for _, row_id in present + empty]
    return sets, orders


# --- Sort keys and cursors --------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Key:
    expression: ColumnElement[Any]
    descending: bool
    type: Any
    nullable: bool = True


def _sort_keys(
    sorts: Sequence[Mapping[str, str]], ctx: _Context, orders: Mapping[str, list[uuid.UUID]]
) -> list[_Key]:
    keys: list[_Key] = []
    for sort in sorts:
        prop = ctx.schema.get(sort["property"])
        if prop is None or prop.type in NOT_SORTABLE:
            continue
        descending = sort["direction"] == "descending"
        stored = DatabaseRow.values[prop.id]
        kind = prop.type
        if kind in COMPUTED:
            order = orders.get(prop.id, [])
            expression = func.array_position(literal(order, ARRAY(Uuid)), Page.id)
            keys.append(_Key(expression, False, Integer()))
            continue
        if kind is T.TITLE:
            expression, type_ = func.lower(Page.title), String()
        elif kind in (T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE):
            expression, type_ = func.lower(stored.astext), String()
        elif kind is T.NUMBER:
            expression, type_ = _number(prop), Double()
        elif kind is T.UNIQUE_ID:
            expression, type_ = DatabaseRow.number, Integer()
        elif kind is T.SUB_PAGES:
            expression, type_ = _subpages(ctx.reader, func.count()).scalar_subquery(), Integer()
        elif kind in (T.SELECT, T.STATUS, T.MULTI_SELECT):
            ids = [option["id"] for option in prop.options]
            item = (
                stored.astext
                if kind is not T.MULTI_SELECT
                else (DatabaseRow.values[(prop.id, "0")].astext)
            )
            expression, type_ = func.array_position(literal(ids, ARRAY(Text)), item), Integer()
        elif kind is T.DATE:
            expression, type_ = DatabaseRow.values[(prop.id, "start")].astext, String()
        elif kind is T.CHECKBOX:
            expression, type_ = _checked(prop), Boolean()
        elif kind in (T.CREATED_TIME, T.LAST_EDITED_TIME):
            column = Page.created_at if kind is T.CREATED_TIME else Page.updated_at
            expression, type_ = column, DateTime(timezone=True)
        else:
            person = (
                DatabaseRow.values[(prop.id, "0")].astext
                if kind is T.PERSON
                else cast(Page.created_by_id if kind is T.CREATED_BY else Page.updated_by_id, Text)
            )
            # The names are read once for the statement, not looked up for every row.
            accounts = select(
                cast(User.id, Text).label("id"), func.lower(User.name).label("name")
            ).where(people.among(User.id, ctx.known))
            if kind is T.PERSON:
                accounts = accounts.union_all(
                    select(cast(Invite.id, Text), literal(INVITED.lower())).where(
                        Invite.accepted_at.is_(None),
                        Invite.workspace_id == _workspace_of(ctx.database_id),
                    )
                )
            named = accounts.subquery()
            names = select(func.jsonb_object_agg(named.c.id, named.c.name))
            expression = names.scalar_subquery().op("->>", return_type=Text())(person)
            type_ = String()
        keys.append(_Key(expression, descending, type_))
    keys.append(_Key(ROW_POSITION, False, Double(), nullable=False))
    keys.append(_Key(Page.created_at, False, DateTime(timezone=True), nullable=False))
    return keys


def _expanded(keys: Sequence[_Key]) -> list[_Key]:
    """Each key that can be empty preceded by whether it is, so that empty values come last."""
    expanded = []
    for key in keys:
        if key.nullable:
            expanded.append(_Key(key.expression.is_(None), False, Boolean(), nullable=False))
        expanded.append(key)
    expanded.append(_Key(Page.id, False, Uuid(), nullable=False))
    return expanded


def _seal(total: int, scope: str) -> str:
    """Ties a total to what it is the total of: a cursor comes back from whoever holds it."""
    return stamp(scope, uuid.UUID(int=0), total)


def _encode(values: Sequence[Any], total: int, scope: str) -> str:
    """The key of the last row of a page, and the total the first page counted, which the next
    ones of the same query (``scope``) repeat instead of counting again."""
    encoded = []
    for value in values:
        if value is None:
            encoded.append(["n", None])
        elif isinstance(value, bool):
            encoded.append(["b", value])
        elif isinstance(value, int):
            encoded.append(["i", value])
        elif isinstance(value, float):
            encoded.append(["f", value])
        elif isinstance(value, datetime):
            encoded.append(["t", value.isoformat()])
        elif isinstance(value, uuid.UUID):
            encoded.append(["u", str(value)])
        else:
            encoded.append(["s", str(value)])
    encoded.append(["c", [total, _seal(total, scope)]])
    raw = json.dumps(encoded, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(cursor: str, count: int, scope: str) -> tuple[list[Any], int | None]:
    """The key to start after, and the total when the cursor was given for this query."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        items = json.loads(raw)
        if not isinstance(items, list) or len(items) not in (count + 1, count + 2):
            raise ValueError
        if len(items) == count + 2:
            # Of the version before: the place and the time of the row each came after
            # whether they were empty, and there was no total.
            *sorted_by, _, place, _, created, row_id = items
            items = [*sorted_by, place if place[0] == "f" else ["f", math.inf], created, row_id]
            seal, total = "", 0
        else:
            _, (total, seal) = items.pop()
        if type(total) is not int or not hmac.compare_digest(str(seal), _seal(total, scope)):
            total = None
        decoded = []
        for tag, value in items:
            decoded.append(
                {
                    "n": lambda _: None,
                    "b": bool,
                    "i": int,
                    "f": float,
                    "t": datetime.fromisoformat,
                    "u": uuid.UUID,
                    "s": str,
                }[tag](value)
            )
        return decoded, total
    except (ValueError, KeyError, TypeError) as error:
        raise invalid(
            "This cursor does not belong to this query: start from the first page"
        ) from error


def _after(keys: Sequence[_Key], last: Sequence[Any]) -> ColumnElement[bool]:
    branches = []
    equal: list[ColumnElement[bool]] = []
    for key, value in zip(keys, last, strict=True):
        if value is None:
            equal.append(key.expression.is_(None))
            continue
        bound = literal(value, key.type)
        beyond = key.expression < bound if key.descending else key.expression > bound
        branches.append(and_(*equal, beyond))
        equal.append(key.expression == bound)
    after = or_(*branches) if branches else false()
    first = keys[0]
    if not first.nullable and not first.descending:
        # Implied by the rest, and what an index in this order starts from.
        after = and_(first.expression >= literal(last[0], first.type), after)
    return after


# --- Groups -----------------------------------------------------------------


def _relation_group_keys(prop: Property, reader: Reader, values: ColumnElement[Any]) -> Select:
    """The readable keys of a relation cell, with the same scope as Computer.related."""
    items = func.jsonb_array_elements_text(values).table_valued("value")
    target = Page.__table__.alias("related_group_row")
    database_id = uuid.UUID(prop.config["database_id"])
    return (
        select(cast(target.c.id, Text).label("value"))
        .select_from(
            items.join(
                target,
                target.c.id
                == case((func.pg_input_is_valid(items.c.value, "uuid"), cast(items.c.value, Uuid))),
            )
        )
        .where(
            target.c.kind == PageKind.ROW,
            target.c.parent_id == database_id,
            target.c.trashed_at.is_(None),
            reader.rows_visible(database_id, target.c),
        )
    )


def _value_key(prop: Property, dates_by: str, zone: tzinfo) -> ColumnElement[Any]:
    """The group of a row whose groups are the values themselves: see :func:`value_key`."""
    if prop.type is T.CHECKBOX:
        return case((_checked(prop), "true"), else_="false")
    if prop.type is T.NUMBER:
        return cast(_number(prop), Text)
    if prop.type is T.TEXT:
        text = func.btrim(func.left(func.btrim(_of_type(prop, "string")), GROUP_TEXT))
        return func.nullif(text, "")
    name = literal(str(zone))
    if prop.type is T.DATE:
        raw = DatabaseRow.values[(prop.id, "start")].astext
        day: ColumnElement[Any] = case(
            (~func.pg_input_is_valid(raw, "timestamptz"), None),
            (func.length(raw) == 10, cast(raw, Date)),
            else_=cast(func.timezone(name, cast(raw, DateTime(timezone=True))), Date),
        )
    else:
        moment = Page.created_at if prop.type is T.CREATED_TIME else Page.updated_at
        day = cast(func.timezone(name, moment), Date)
    if dates_by == "week":
        day = func.date_trunc("week", cast(day, DateTime()))
    return func.to_char(cast(day, DateTime()), _KEY_FORMATS[dates_by])


_KEY_FORMATS = {"day": "YYYY-MM-DD", "week": "YYYY-MM-DD", "month": "YYYY-MM", "year": "YYYY"}


def value_key(prop: Property, value: Any, dates_by: str, zone: tzinfo) -> str | None:
    """The group of a value read in Python, by the rule of :func:`_value_key`."""
    if prop.type is T.CHECKBOX:
        return "true" if value else "false"
    if value is None:
        return None
    if prop.type is T.NUMBER:
        text = repr(float(value))
        return text.removesuffix(".0")
    if prop.type is T.TEXT:
        return str(value).strip()[:GROUP_TEXT].strip() or None
    if isinstance(value, Mapping):
        value = value["start"]
        value = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    day = value.astimezone(zone).date() if isinstance(value, datetime) else value
    if dates_by == "week":
        day -= timedelta(days=day.weekday())
    return day.isoformat()[: {"year": 4, "month": 7}.get(dates_by, 10)]


def _group_condition(
    prop: Property, key: str | None, reader: Reader, dates_by: str, zone: tzinfo
) -> ColumnElement[bool]:
    if prop.type in _BY_VALUE:
        value = _value_key(prop, dates_by, zone)
        return value.is_(None) if key is None else _bool(value == key)
    stored = DatabaseRow.values[prop.id]
    if prop.type in (T.SELECT, T.STATUS):
        return stored.astext.is_(None) if key is None else _bool(stored.astext == key)
    if prop.type is T.RELATION:
        related = _relation_group_keys(prop, reader, _list(prop)).correlate(DatabaseRow)
        if key is None:
            return ~related.exists()
        return related.where(related.selected_columns.value == key).exists()
    if key is None:
        return func.jsonb_array_length(_list(prop)) == 0
    return _bool(DatabaseRow.values.contains({prop.id: [key]}))


def nests(prop: Property | None, schema: Schema) -> bool:
    """Whether a property can hold the parent of a row: a relation of the database to itself
    whose other side, in the same database, lists the sub-items."""
    return (
        prop is not None
        and prop.type is T.RELATION
        and bool(prop.config.get("two_way"))
        and schema.get(str(prop.config.get("related_property_id"))) is not None
    )


async def _group_counts(
    session: AsyncSession,
    matching: Select,
    prop: Property,
    reader: Reader,
    dates_by: str,
    zone: tzinfo,
) -> dict[str | None, int]:
    stored = DatabaseRow.values[prop.id]
    if prop.type in (T.SELECT, T.STATUS) or prop.type in _BY_VALUE:
        key = _value_key(prop, dates_by, zone) if prop.type in _BY_VALUE else stored.astext
        rows_ = matching.with_only_columns(Page.id, key.label("key")).subquery()
        statement = select(rows_.c.key, func.count()).group_by(rows_.c.key)
    else:
        rows_ = matching.with_only_columns(
            Page.id.label("id"), _list(prop).label("elements")
        ).subquery()
        if prop.type is T.RELATION:
            items = _relation_group_keys(prop, reader, rows_.c.elements).correlate(rows_).lateral()
        else:
            items = func.jsonb_array_elements_text(rows_.c.elements).table_valued("value").lateral()
        statement = (
            select(items.c.value, func.count(func.distinct(rows_.c.id)))
            .select_from(rows_.outerjoin(items, true()))
            .group_by(items.c.value)
        )
    return {row[0]: row[1] for row in await session.execute(statement)}


async def time_zone_of(session: AsyncSession, database_id: uuid.UUID) -> tzinfo:
    workspace = await session.scalar(
        select(Workspace)
        .join(Page, Page.workspace_id == Workspace.id)
        .where(Page.id == database_id)
    )
    return ZoneInfo(get_settings(workspace).time_zone) if workspace else UTC


def dates_by_of(config: Mapping[str, Any]) -> str:
    return config.get("group_dates_by") or "month"


async def groups_of(
    session: AsyncSession,
    computer: Computer,
    matching: Select,
    prop: Property,
    config: Mapping[str, Any],
    zone: tzinfo,
) -> list[dict[str, Any]]:
    counts = await _group_counts(
        session, matching, prop, computer.reader, dates_by_of(config), zone
    )
    labels: dict[str, dict[str, Any]] = {}
    if prop.type is T.PERSON:
        people = [uuid.UUID(key) for key in counts if key is not None]
        await computer.load_users(people)
        known = sorted(people, key=lambda user: (computer.users.get(user, "").casefold(), user))
        keys: list[str | None] = [None, *(str(user) for user in known)]
    elif prop.type is T.RELATION:
        ids = [uuid.UUID(key) for key in counts if key is not None]
        related = []
        for batch in itertools.batched(ids, REFERENCE_BATCH):
            related.extend(await computer.related_rows(prop, batch))
        related.sort(key=lambda row: (row.title.casefold(), row.id))
        labels = {
            str(row.id): {"id": str(row.id), "title": row.title, "icon": row.icon}
            for row in related
        }
        keys = [None, *labels]
    elif prop.type is T.CHECKBOX:
        keys = ["false", "true"]
    elif prop.type in _BY_VALUE:
        values = [key for key in counts if key is not None]
        if prop.type is T.NUMBER:
            values.sort(key=float)
        else:
            values.sort(key=lambda value: (value.casefold(), value))
        keys = [None, *values]
    else:
        keys = [None, *(option["id"] for option in prop.options)]
    preferred = [key for key in config.get("group_order") or [] if key in keys]
    keys = preferred + [key for key in keys if key not in preferred]
    hidden = set(config.get("hidden_groups") or [])
    groups = [{"key": key, "count": counts.get(key, 0), "hidden": key in hidden} for key in keys]
    for group in groups:
        if group["key"] in labels:
            group["relation"] = labels[group["key"]]
    if config.get("hide_empty_groups"):
        groups = [
            group
            for group in groups
            if group["count"] or (group["key"] is None and config.get("show_empty_no_value"))
        ]
    return groups


# --- Running a query --------------------------------------------------------


@dataclass
class QuerySpec:
    """What to run: a saved view and, on top of it, an ad-hoc filter and sorts.

    ``filter`` is AND-ed with the filter of the view, or with ``filter_mode``
    ``"replace"`` it takes its place for this query (the view is not changed):
    no filter then means no condition at all. ``sorts`` and ``group_by``
    replace those of the view when given. ``use_view_group`` controls whether an
    absent ``group_by`` inherits the saved grouping. ``group`` limits the rows (not the
    group counts) to one group: ``{"key": <option id, user id, related row id or null>}``.
    """

    view_id: uuid.UUID | None = None
    filter: Mapping[str, Any] | None = None
    filter_mode: str = "and"
    # Further conditions, whatever the filters: checked apart, so that a filter at its limits
    # can still be narrowed by the page the view is shown in.
    narrow: Sequence[Mapping[str, Any]] = ()
    sorts: list[Mapping[str, Any]] | None = None
    group_by: str | None = None
    # How dates make groups, in place of what the view says.
    group_dates_by: str | None = None
    # Only the rows in one group of another property, totals and group counts included: the
    # lane of a board, the sub-items of a row. {"property", "key", "dates_by"}
    within: Mapping[str, Any] | None = None
    # Only the rows that no other row found holds through this relation of the database to
    # itself: the first level of a table of items and sub-items.
    roots_by: str | None = None
    use_view_group: bool = True
    group: Mapping[str, Any] | None = None
    search: str | None = None
    cursor: str | None = None
    limit: int = 50
    chart_only: bool = False
    chart_bucket: charts.ChartBucketKey | None = None
    # The page the view is shown in, for conditions on THIS_PAGE. Without one, and for a view
    # that belongs to no page either, a filter with such a condition matches nothing.
    page_id: uuid.UUID | None = None


@dataclass
class QueryResult:
    rows: list[dict[str, Any]]
    users: dict[str, str]
    total: int
    next_cursor: str | None
    groups: list[dict[str, Any]] | None
    # The attachments the cells and groups name, the related rows' ones included.
    files: frozenset[uuid.UUID] = frozenset()
    chart: charts.ChartResult | None = None
    filter_revision: int | None = None
    # Those of ``users`` who have not joined yet.
    invited: frozenset[str] = frozenset()


def _agent_of(
    writer: Mapping[str, Any] | None, level_rank: int, user_id: uuid.UUID | None = None
) -> dict[str, Any] | None:
    """The agent a person wrote through, for a person it still wrote for. Not once the row was
    made less confidential since: who reads it now may not have been able to read it then."""
    if not writer or writer.get("level_rank") is None or writer["level_rank"] > level_rank:
        return None
    if user_id is not None and writer.get("user_id") not in (None, str(user_id)):
        return None
    return {"agent": writer["agent"], "client_name": writer.get("client_name")}


def row_json(row: RowData, cells: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.id,
        "database_id": row.database_id,
        "project_id": row.project_id,
        "number": row.number,
        "title": row.title,
        "icon": row.icon,
        "level_rank": row.level_rank,
        "version": row.version,
        "position": row.position,
        "created_at": row.created_at,
        "created_by_id": row.created_by_id,
        "created_by_agent": _agent_of(row.created_by_agent, row.level_rank),
        "updated_at": row.updated_at,
        "updated_by_id": row.updated_by_id,
        "updated_by_agent": _agent_of(row.updated_by_agent, row.level_rank, row.updated_by_id),
        "trashed_at": row.trashed_at,
        "public_form_submission": row.public_form_submission,
        "cover": cover_of(row.cover_attachment_id, row.cover_token, row.cover_offset),
        "values": cells,
    }


@dataclass
class Plan:
    """A query compiled for one caller: the matching rows and their order."""

    schema: Schema
    config: dict[str, Any]
    computer: Computer
    matching: Select
    keys: list[_Key]
    group_prop: Property | None
    layout: DatabaseViewLayout | None
    filter_revision: int | None
    # The time zone of the workspace, in which days begin and end.
    zone: tzinfo
    ctx: "_Context"
    database_id: uuid.UUID

    def stored(self) -> Select:
        """The matching rows, for a statement that reads their values: the values of one
        database are found by an index, where a join from its pages looks each row up."""
        return self.matching.where(DatabaseRow.database_id == self.database_id)

    def ordered(self) -> Select:
        columns = (key.expression.label(f"k{i}") for i, key in enumerate(self.keys))
        # Every row page has its values: said here, so that the index of their order serves.
        return (
            self.stored()
            .add_columns(*columns)
            .order_by(
                *(
                    key.expression.desc() if key.descending else key.expression.asc()
                    for key in self.keys
                )
            )
        )


async def plan(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    spec: QuerySpec,
    *,
    now: datetime | None = None,
    track: bool = False,
) -> Plan:
    """Compile a view, or an ad-hoc filter and sorts, for the rows the caller can read. With
    ``track``, the computer also reads what the conditions on references look for in SQL
    (:func:`_reference_targets`), for a caller that passes on what a result was made from."""
    return await plan_for_reader(
        session, Reader(principal), found.database, spec, now=now, track=track
    )


async def _joined(
    session: AsyncSession, database: Database, schema: Schema, tree: Any
) -> dict[str, str]:
    """The accounts of the invitations a filter names that were accepted since: filters kept
    out of the views, in a page or by a client, still say who was invited."""
    named = {
        uuid.UUID(leaf["value"])
        for leaf in _leaves(tree)
        if (prop := schema.get(leaf["property"])) is not None
        and prop.type is T.PERSON
        and isinstance(leaf.get("value"), str)
        and leaf["value"] != "me"
    }
    found = await invited.joined_among(session, _workspace_of(database.id), named)
    return {str(old): str(new) for old, new in found.items()}


async def plan_for_reader(
    session: AsyncSession,
    reader: Reader,
    database: Database,
    spec: QuerySpec,
    *,
    now: datetime | None = None,
    track: bool = False,
) -> Plan:
    schema = Schema(database.properties)
    config: dict[str, Any] = {}
    layout = None
    filter_revision = None
    owner = None
    if spec.view_id is not None:
        view = await session.get(DatabaseView, spec.view_id)
        if view is None or view.database_id != database.id or view.deleted_at is not None:
            raise not_found("View")
        if view.page_id is not None:
            # The view of a block in a page is read only by those who read that page, and
            # what it answers is made from that page too: loaded as a row of the session,
            # it is in the checks and the provenance of what the call returns.
            owner = await session.scalar(
                select(Page).where(
                    Page.id == view.page_id,
                    reader.page_visible(
                        Page.id, Page.project_id, Page.level_rank, Page.audience_id
                    ),
                )
            )
            if owner is None:
                raise not_found("View")
        layout = view.layout
        config = view.active_config
        filter_revision = view.filter_revision
    saved_filter = config.get("filter")
    suspended = any(leaf.get("needs_repair") is True for leaf in _leaves(saved_filter))
    moment = now or datetime.now(UTC)
    zone = await time_zone_of(session, database.id)
    computer = Computer(session, reader, now=moment)
    computer.use_schema(database.id, schema)
    if owner is not None:
        computer.consumed_pages[owner.id] = (owner.project_id, owner.level_rank)
    # The filter of the view as it was shown, edited: the conditions shown with their operand
    # hidden find what the saved ones find.
    restoring = bool(not suspended and saved_filter and _shows_hidden(spec.filter))
    # A page cell names pages of the project of its row, which is that of the database.
    project_id = (
        await session.scalar(select(Page.project_id).where(Page.id == database.id))
        if restoring or any(prop.type is T.PAGE for prop in schema.all)
        else None
    )
    filters = []
    if not suspended:
        if spec.filter_mode != "replace" and (saved := usable_filter(saved_filter, schema)):
            filters.append(saved)
        if spec.filter:
            if restoring and project_id is not None:
                from syna.databases import views

                filters.append(
                    await views.clean_saved_filter(
                        computer,
                        schema,
                        saved_filter,
                        spec.filter,
                        project_id=project_id,
                        require_all=False,
                    )
                )
            else:
                filters.append(clean_filter(spec.filter, schema))
        if spec.narrow:
            filters.append(clean_filter({"and": [*spec.narrow]}, schema))
    tree = {"and": filters} if filters else None
    if tree and (joined := await _joined(session, database, schema, tree)):
        tree = invited.renamed(tree, joined)
    nowhere = False
    if tree is not None and any(_stands_for_page(leaf, schema) for leaf in _leaves(tree)):
        page_id = spec.page_id or (owner.id if owner is not None else None)
        if page_id is None:
            nowhere = True
        else:
            tree = await _on_page(tree, page_id, schema, computer)
    sorts = []
    if not (suspended or spec.chart_only or spec.chart_bucket is not None):
        sorts = (
            clean_sorts(spec.sorts, schema) if spec.sorts is not None else config.get("sorts", [])
        )
    group_by = spec.group_by
    if group_by is None and spec.use_view_group:
        group_by = config.get("group_by")
    if spec.group_dates_by is not None:
        config = {**config, "group_dates_by": spec.group_dates_by}
    group_prop = schema.get(group_by) if group_by else None
    if (
        group_by
        and spec.group_by is not None
        and (group_prop is None or group_prop.type not in GROUPABLE)
    ):
        raise invalid(
            "Rows can be grouped by a select, multi-select, status, person, relation, checkbox, "
            "number, text or date property"
        )
    if group_prop is not None and group_prop.type not in GROUPABLE:
        group_prop = None

    base = rows_select().where(
        Page.parent_id == database.id,
        Page.trashed_at.is_(None),
        reader.rows_visible(database.id),
    )
    if spec.search:
        base = base.where(Page.title.ilike(_like(spec.search[:200], "%x%"), escape="\\"))

    ctx = _Context(
        database.id,
        schema,
        reader,
        reader.principal.user_id if reader.principal else None,
        moment.astimezone(zone).date(),
        zone,
        known=await people.seen(
            session, reader.principal, (await session.get_one(Page, database.id)).workspace_id
        )
        if reader.principal
        else None,
    )
    leaves = _leaves(tree)
    relation_targets = []
    page_targets = []
    for leaf in leaves:
        prop = schema.get(leaf["property"])
        if prop is None or prop.type not in (T.RELATION, T.PAGE, T.MENTION):
            continue
        if leaf["operator"] in ("contains", "does_not_contain"):
            if prop.type is T.MENTION:
                key = f"@{ctx.user_id}" if leaf["value"] == "@me" else leaf["value"]
                ctx.readable_targets.update(item["id"] for item in await computer.mentions([key]))
                continue
            try:
                target = _uuid_text(leaf["value"], "a row")
            except ApiError:
                continue
            (page_targets if prop.type is T.PAGE else relation_targets).append(target)
    if page_targets and project_id is not None:
        linked = await computer.linked_pages(page_targets, project_id)
        # Which rows contain a page depends on it being readable: linked_pages notes it.
        ctx.readable_targets.update(str(page.id) for page in linked)
    if relation_targets:
        await computer.load_rows(uuid.UUID(target) for target in relation_targets)
        readable_rows = {
            target
            for target in relation_targets
            if isinstance(computer.rows.get(uuid.UUID(target)), RowData)
        }
        ctx.readable_targets.update(readable_rows)
        for target in readable_rows:
            # Which rows contain it depends on it being readable.
            computer.consume(computer.rows[uuid.UUID(target)])
    ctx.computed, orders = await _computed_inputs(
        session, computer, base, schema, leaves, sorts, ctx.today
    )
    if track:
        await _reference_targets(session, computer, base, schema, leaves, project_id)
        if any(
            (prop := schema.get(item["property"])) is not None and prop.type is T.SUB_PAGES
            for item in (*leaves, *sorts)
        ):
            parents = base.with_only_columns(Page.project_id, Page.id)
            children = await session.execute(
                select(Page.id, Page.project_id, Page.level_rank).where(
                    tuple_(Page.project_id, Page.parent_id).in_(parents),
                    readable_subpage(reader),
                )
            )
            computer.consumed_subpages.update(
                (child.id, (child.project_id, child.level_rank)) for child in children
            )
    matching = base.where(false() if suspended or nowhere else compile_filter(tree, ctx))
    if spec.within is not None:
        inside = schema.get(str(spec.within.get("property")))
        if inside is None or inside.type not in GROUPABLE:
            raise invalid("within names a property rows can be grouped by")
        key = spec.within.get("key")
        dates_by = spec.within.get("dates_by") or "month"
        matching = matching.where(
            _group_condition(inside, None if key is None else str(key), reader, dates_by, zone)
        )
    if spec.roots_by is not None:
        parent = schema.get(spec.roots_by)
        if not nests(parent, schema):
            raise invalid("roots_by names a two-way relation of the database to itself")
        found_rows = matching.with_only_columns(Page.id.label("id")).subquery()
        parents = _relation_group_keys(parent, reader, _list(parent)).correlate(DatabaseRow)
        holder = parents.selected_columns.value
        matching = matching.where(
            ~parents.where(
                holder.in_(select(cast(found_rows.c.id, Text))),
                holder != cast(DatabaseRow.id, Text),
            ).exists()
        )
    keys = _expanded(_sort_keys(sorts, ctx, orders))
    if tree is not None:
        matching = matching.where(DatabaseRow.database_id == database.id)
    return Plan(
        schema,
        config,
        computer,
        matching,
        keys,
        group_prop,
        layout,
        filter_revision,
        zone,
        ctx,
        database.id,
    )


async def _reference_targets(
    session: AsyncSession,
    computer: Computer,
    base: Select,
    schema: Schema,
    leaves: Sequence[Mapping[str, Any]],
    project_id: uuid.UUID | None,
) -> None:
    """Whether a relation, page or files cell is empty is decided in SQL by the rows, pages
    and files it points to that the reader can read (:func:`_references`): which rows match
    depends on them. The computer reads them, so that they count among what the result was
    made from."""
    for leaf in leaves:
        prop = schema.get(leaf["property"])
        if (
            prop is None
            or prop.type not in (T.RELATION, T.FILES, T.PAGE, T.MENTION)
            or leaf["operator"] not in ("is_empty", "is_not_empty")
        ):
            continue
        ids: set[uuid.UUID] = set()
        for value in await session.scalars(base.with_only_columns(DatabaseRow.values[prop.id])):
            ids.update(_uuids(value))
        for batch in itertools.batched(ids, REFERENCE_BATCH):
            if prop.type is T.FILES:
                await computer.load_files(batch)
                computer.consume_files(batch)
                continue
            if prop.type is T.MENTION:
                await computer.mentions([str(item) for item in batch])
                continue
            if prop.type is T.PAGE:
                if project_id is not None:
                    await computer.linked_pages(list(batch), project_id)
                continue
            await computer.load_rows(batch)
            for row_id in batch:
                if isinstance(found := computer.rows.get(row_id), RowData):
                    computer.consume(found)


def _total_scope(principal: Principal, database: Database, spec: QuerySpec, plan: Plan) -> str:
    """Who asks for the rows of what: another reader, filter, group or day counts its own."""
    reader = (
        principal.user_id,
        principal.token_id,
        principal.workspace_id,
        None if principal.project_ids is None else sorted(principal.project_ids),
        principal.max_level_rank,
        principal.include_conversations,
    )
    asked = replace(spec, cursor=None, limit=0)
    today = plan.computer.now.astimezone(plan.zone).date()
    return repr(
        ("rows.total", reader, database.id, database.schema_version, asked, plan.config, today)
    )


async def query(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    spec: QuerySpec,
    *,
    now: datetime | None = None,
    used: Used | None = None,
) -> QueryResult:
    """Run a view, or an ad-hoc filter and sorts, over the rows the caller can read.

    Returns one page of rows with their cells (formulas and rollups computed),
    the number of matching rows, the group counts when the rows are grouped,
    and the names of the people the cells show. Only the first page counts: the ones after a
    cursor repeat its total and carry no groups. ``used`` receives the rows all of it
    was made from: those counted, shown, related, rolled up or filtered on.
    """
    compiled = await plan(session, principal, found, spec, now=now, track=used is not None)
    schema, computer, matching = compiled.schema, compiled.computer, compiled.matching
    if used is not None and not spec.chart_only:
        await used.count(session, matching)
    groups = None
    counted = None
    if compiled.group_prop is not None:
        if not spec.chart_only and spec.chart_bucket is None and not spec.cursor:
            groups = await groups_of(
                session,
                computer,
                compiled.stored(),
                compiled.group_prop,
                compiled.config,
                compiled.zone,
            )
        if spec.group is not None:
            key = spec.group.get("key")
            counted = next((group["count"] for group in groups or [] if group["key"] == key), None)
            matching = matching.where(
                _group_condition(
                    compiled.group_prop,
                    None if key is None else str(key),
                    computer.reader,
                    dates_by_of(compiled.config),
                    compiled.zone,
                )
            )
            compiled.matching = matching
    chart = None
    if (
        spec.chart_only or spec.chart_bucket is not None
    ) and compiled.layout != DatabaseViewLayout.CHART:
        raise invalid("Select a chart view to query its chart")
    if compiled.layout == DatabaseViewLayout.CHART and (
        not spec.cursor or spec.chart_only or spec.chart_bucket
    ):
        run = await charts.calculate(
            session, compiled, drill=spec.chart_bucket, track=spec.chart_only and used is not None
        )
        chart = run.chart
        if spec.chart_only:
            if used is not None:
                used.take(computer)
            total = len(run.members) if spec.chart_bucket is not None else run.total
            return QueryResult(
                [], {}, total, None, None, chart=chart, filter_revision=compiled.filter_revision
            )
        if spec.chart_bucket is not None:
            matching = matching.where(Page.id.in_(run.members))
            compiled.matching = matching
    keys = compiled.keys
    page = compiled.ordered()
    total = counted
    scope = _total_scope(principal, found.database, spec, compiled)
    if spec.cursor:
        last_key, total = _decode(spec.cursor, len(keys), scope)
        page = page.where(_after(keys, last_key))
    if total is None:
        total = await session.scalar(select(func.count()).select_from(matching.subquery())) or 0

    limit = max(1, min(spec.limit, MAX_LIMIT))
    records = (await session.execute(page.limit(limit + 1))).all()
    next_cursor = None
    if len(records) > limit:
        records = records[:limit]
        last = records[-1]
        next_cursor = _encode([getattr(last, f"k{i}") for i in range(len(keys))], total, scope)

    rows = [row_from(record) for record in records]
    computer.remember(rows)
    await computer.prepare(rows, schema)
    output = [row_json(row, await computer.cells(row, schema)) for row in rows]
    colors = await _colors_of(session, compiled, [row.id for row in rows])
    for row, shown in zip(rows, output, strict=True):
        if row.id in colors:
            shown["colors"] = colors[row.id]
    if used is not None:
        used.take(computer)
    return QueryResult(
        rows=output,
        users={str(user): name for user, name in computer.users.items()},
        invited=frozenset(str(user) for user in computer.invited),
        total=total,
        next_cursor=next_cursor,
        groups=groups,
        files=computer.files_read(),
        chart=chart if spec.chart_bucket is None or (chart and chart.error) else None,
        filter_revision=compiled.filter_revision,
    )
