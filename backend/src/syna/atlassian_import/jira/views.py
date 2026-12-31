"""The boards and the saved filters of Jira as views of the database of a project.

A filter becomes one only when a view says the same: the same issues, for whoever opens it. A
condition nobody can write here (a text search, the history of a field, a function of an app)
leaves the whole filter out, with what stopped it. A view is for everybody who reads the
database: so is a filter only when all of them could see it in Jira.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from syna.atlassian_import.jira.columns import Column
from syna.atlassian_import.jira.jql import (
    EMPTY,
    HISTORY,
    Condition,
    Function,
    Group,
    Node,
    Query,
    Unreadable,
    Value,
    parse,
)
from syna.atlassian_import.model import Board, Project
from syna.atlassian_import.people import People
from syna.databases.properties import PropertyType, Schema
from syna.databases.query import NOT_SORTABLE, clean_filter
from syna.errors import ApiError

type Json = dict[str, Any]
T = PropertyType

# The names of JQL for the columns.
_FIELDS = {
    "issuetype": "type",
    "type": "type",
    "status": "status",
    "priority": "priority",
    "resolution": "resolution",
    "assignee": "assignee",
    "reporter": "reporter",
    "creator": "creator",
    "labels": "labels",
    "component": "components",
    "fixversion": "fixVersions",
    "affectedversion": "versions",
    "created": "created",
    "createddate": "created",
    "updated": "updated",
    "updateddate": "updated",
    "resolved": "resolutiondate",
    "resolutiondate": "resolutiondate",
    "due": "duedate",
    "duedate": "duedate",
    "votes": "votes",
    "watcher": "watchers",
    "key": "key",
    "issuekey": "key",
    "issue": "key",
    "id": "key",
    "parent": "parent",
    "sprint": "sprint",
    "summary": "title",
}
_CATEGORIES = {
    "to do": "to_do",
    "new": "to_do",
    "in progress": "in_progress",
    "indeterminate": "in_progress",
    "done": "complete",
}
_DATES = frozenset({T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
_LISTS = frozenset({T.MULTI_SELECT, T.PERSON, T.RELATION})
# Always filled in: nothing to say about those without one.
_ALWAYS = frozenset({"type", "status", "created", "updated", "key", "title"})
_DAY = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?: \d{1,2}:\d{2})?")
_AGO = re.compile(r"([+-]?)(\d+)\s*([dw])")
_RELATIVE = {
    0: "today",
    1: "tomorrow",
    -1: "yesterday",
    -7: "one_week_ago",
    7: "one_week_from_now",
    -30: "one_month_ago",
    30: "one_month_from_now",
}
_OPERATORS = {">": "after", ">=": "on_or_after", "<": "before", "<=": "on_or_before", "=": "equals"}


class Unsayable(ValueError):
    """What a view cannot say: the word that stopped it."""


@dataclass(slots=True)
class View:
    name: str
    layout: str
    # Only what differs from a new view.
    config: Json
    # What was not carried, as a code; None when nothing.
    code: str | None = None


@dataclass(slots=True)
class Scope:
    """What the conditions of a query name, in one project."""

    project: Project
    columns: Mapping[str, Column]
    people: People
    # The row of an issue by its key, and of a sprint by its id or its name.
    issue: Callable[[str], str | None]
    sprints: Mapping[str, str]
    # The number of an issue of this project, by its key.
    number: Callable[[str], int | None]
    # Custom fields by name in lower case; None for a name two fields have.
    fields: Mapping[str, str | None]
    # The priorities, the highest first.
    priorities: tuple[str, ...] = ()


@dataclass(slots=True)
class _Said:
    """A condition that is always met, or never: about the project."""

    always: bool


@dataclass(slots=True)
class Translation:
    filter: Json | None = None
    sorts: list[Json] = field(default_factory=list)
    code: str | None = None


def projects_of(query: Query, projects: Iterable[Project]) -> tuple[Project, ...]:
    """The projects a query is about, from the conditions all its issues meet; none when it does
    not name them."""
    where = query.where
    parts = where.parts if isinstance(where, Group) and where.join == "and" else (where,)
    known = {}
    for project in projects:
        known |= dict.fromkeys(
            (project.key.casefold(), project.name.casefold(), project.id), project
        )
    for part in parts:
        if isinstance(part, Condition) and part.field == "project" and part.operator in ("=", "in"):
            found = [known.get(value.casefold()) for value in part.values if isinstance(value, str)]
            return tuple({one.id: one for one in found if one is not None}.values())
    return ()


def read(query: str) -> Query | None:
    try:
        return parse(query)
    except Unreadable:
        return None


class Translator:
    def __init__(self, scope: Scope, schema: Schema) -> None:
        self.scope, self.schema = scope, schema
        self._whole_days = False

    def translate(self, query: Query) -> Translation:
        """Raises :class:`Unsayable` when a view cannot say which issues these are."""
        self._whole_days = False
        out = Translation()
        if query.where is not None:
            found = self._node(query.where)
            if isinstance(found, _Said):
                if not found.always:
                    raise Unsayable("project")
            else:
                try:
                    out.filter = clean_filter(found, self.schema)
                except ApiError as exc:
                    raise Unsayable("depth") from exc
        out.sorts, whole = self._sorts(query)
        if self._whole_days:
            out.code = "filter.whole_days"
        elif not whole:
            out.code = "filter.order_changed"
        return out

    def _sorts(self, query: Query) -> tuple[list[Json], bool]:
        found, whole = [], True
        for name, descending in query.order:
            if name == "rank":
                # The order of the rows, which comes after every other.
                whole &= not descending
                break
            column = self._column(name)
            if column is None or column.type in NOT_SORTABLE:
                whole = False
                continue
            if descending is None:
                # As Jira does when it is not said: the newest and the most urgent first.
                descending = column.type in _DATES or column.key == "priority"
            if column.key == "priority":
                # The highest is the first of the list here.
                descending = not descending
            found.append(
                {"property": column.id, "direction": "descending" if descending else "ascending"}
            )
        return found[:10], whole

    # Conditions.

    def _node(self, node: Node) -> Json | _Said:
        if isinstance(node, Condition):
            return self._condition(node)
        parts: list[Json] = []
        for part in node.parts:
            found = self._node(part)
            if isinstance(found, _Said):
                if found.always is (node.join == "or"):
                    return found
                continue
            inside = found.get(node.join)
            parts += inside if inside is not None else [found]
        if not parts:
            return _Said(node.join == "and")
        return parts[0] if len(parts) == 1 else {node.join: parts}

    def _column(self, name: str) -> Column | None:
        if name.startswith("cf["):
            return self.scope.columns.get(f"customfield_{name[3:-1]}")
        key = _FIELDS.get(name)
        if key is None:
            key = self.scope.fields.get(name)
        return self.scope.columns.get(key) if key else None

    def _condition(self, one: Condition) -> Json | _Said:
        if one.field == "project":
            return self._project(one)
        if one.field == "statuscategory":
            return self._category(one)
        column = self._column(one.field)
        if column is None or one.operator in ("~", "!~", *HISTORY):
            raise Unsayable(one.field)
        if one.operator in ("is", "is not") or one.values == (EMPTY,):
            if one.values != (EMPTY,):
                raise Unsayable(one.field)
            return self._empty(column, none=one.operator in ("is", "=", "in"))
        if EMPTY in one.values:
            some = tuple(value for value in one.values if value is not EMPTY)
            if one.operator == "in":
                left = self._condition(Condition(one.field, "in", some))
                return self._join("or", [left, self._empty(column, none=True)])
            left = self._condition(Condition(one.field, "not in", some))
            return self._join("and", [left, self._empty(column, none=False)])
        if column.key == "resolution" and one.values == ("Unresolved",):
            return self._empty(column, none=one.operator in ("=", "in"))
        if column.type in _DATES:
            return self._date(column, one)
        if column.type is T.UNIQUE_ID:
            return self._key(column, one)
        if column.type is T.NUMBER:
            return self._number(column, one)
        if column.key == "priority" and one.operator in ("<", ">", "<=", ">="):
            return self._priority(column, one)
        if column.type in (T.SELECT, T.STATUS, *_LISTS, T.CREATED_BY):
            return self._values(column, one)
        raise Unsayable(one.field)

    def _join(self, join: str, parts: list[Json | _Said]) -> Json:
        return {join: [part for part in parts if not isinstance(part, _Said)]}

    def _leaf(self, column: Column, operator: str, value: Any = None) -> Json:
        return {"property": column.id, "operator": operator, "value": value}

    def _empty(self, column: Column, *, none: bool) -> Json | _Said:
        if column.key in _ALWAYS:
            return _Said(not none)
        if column.type is T.CREATED_BY:
            raise Unsayable(column.key)
        # Whoever has no account here is somebody all the same, and so is a label of few.
        names = self.scope.columns.get(f"{column.key}:names") or self.scope.columns.get(
            f"{column.key}:kept"
        )
        operator = "is_empty" if none else "is_not_empty"
        leaf = self._leaf(column, operator)
        if names is None:
            return leaf
        return {"and" if none else "or": [leaf, self._leaf(names, operator)]}

    def _filled(self, column: Column, leaf: Json) -> Json:
        """In Jira nothing is neither equal to a value nor different from it."""
        if column.key in _ALWAYS:
            return leaf
        there = self._empty(column, none=False)
        assert not isinstance(there, _Said)
        return {"and": [there, *(leaf.get("and") or [leaf])]}

    def _project(self, one: Condition) -> _Said:
        project = self.scope.project
        mine = {project.key.casefold(), project.name.casefold(), project.id}
        if not all(isinstance(value, str) for value in one.values):
            raise Unsayable("project")
        named = any(str(value).casefold() in mine for value in one.values)
        if one.operator in ("=", "in"):
            return _Said(named)
        if one.operator in ("!=", "not in"):
            return _Said(not named)
        raise Unsayable("project")

    def _category(self, one: Condition) -> Json:
        status = self.scope.columns["status"]
        groups = {
            _CATEGORIES.get(value.casefold()) for value in one.values if isinstance(value, str)
        }
        if None in groups or len(groups) != len(one.values):
            raise Unsayable("statuscategory")
        ids = [option["id"] for option in status.config["options"] if option["group"] in groups]
        operators = {"=": "is_any_of", "in": "is_any_of", "!=": "is_none_of"}
        operator = {**operators, "not in": "is_none_of"}.get(one.operator)
        if operator is None:
            raise Unsayable("statuscategory")
        return self._leaf(status, operator, ids)

    def _values(self, column: Column, one: Condition) -> Json:
        if one.operator not in ("=", "!=", "in", "not in"):
            raise Unsayable(one.field)
        ids = [self._value(column, value) for value in one.values]
        negated = one.operator in ("!=", "not in")
        if column.type in (T.SELECT, T.STATUS):
            leaf = self._leaf(column, "is_none_of" if negated else "is_any_of", ids)
            return self._filled(column, leaf) if negated else leaf
        if column.type is T.CREATED_BY:
            if len(ids) > 1 or negated:
                raise Unsayable(one.field)
            return self._leaf(column, "equals", ids[0])
        operator = "does_not_contain" if negated else "contains"
        leaves = [self._leaf(column, operator, id) for id in ids]
        if negated:
            return self._filled(column, {"and": leaves})
        return leaves[0] if len(leaves) == 1 else {"or": leaves}

    def _value(self, column: Column, value: Value) -> str:
        if column.type in (T.PERSON, T.CREATED_BY):
            return self._person(column, value)
        if not isinstance(value, str):
            raise Unsayable(column.key if not isinstance(value, Function) else value.name)
        if column.type is T.RELATION:
            found = (
                self.scope.sprints.get(value.casefold())
                if column.key == "sprint"
                else self.scope.issue(value)
            )
            if found is None:
                raise Unsayable(column.key)
            return found
        wanted = " ".join(value.split()).casefold()
        for option in column.config["options"]:
            if option["name"].casefold() == wanted:
                return option["id"]
        if value in column.options:
            return column.options[value]
        raise Unsayable(column.key)

    def _person(self, column: Column, value: Value) -> str:
        if isinstance(value, Function):
            if value.name == "currentuser" and not value.args:
                return "me"
            raise Unsayable(value.name)
        person = self.scope.people.person(value) if isinstance(value, str) else None
        account = self.scope.people.author(person.key).user_id if person else None
        if account is None:
            raise Unsayable(column.key)
        return str(account)

    def _priority(self, column: Column, one: Condition) -> Json:
        ids = [column.options[id] for id in self.scope.priorities if id in column.options]
        chosen = self._value(column, one.values[0])
        at = ids.index(chosen) if chosen in ids else None
        if at is None:
            raise Unsayable("priority")
        some = {
            ">": ids[:at],
            ">=": ids[: at + 1],
            "<": ids[at + 1 :],
            "<=": ids[at:],
        }[one.operator]
        return self._leaf(column, "is_any_of", some)

    def _number(self, column: Column, one: Condition) -> Json:
        operators = {
            "=": "equals",
            "!=": "does_not_equal",
            ">": "greater_than",
            "<": "less_than",
            ">=": "greater_than_or_equal_to",
            "<=": "less_than_or_equal_to",
        }
        value = one.values[0]
        # An estimate is asked for with a unit, "4h", and rounded as the site says.
        if one.operator not in operators or not isinstance(value, str) or column.shape == "hours":
            raise Unsayable(one.field)
        try:
            number = float(value)
        except ValueError:
            raise Unsayable(one.field) from None
        leaf = self._leaf(column, operators[one.operator], number)
        return self._filled(column, leaf) if one.operator == "!=" else leaf

    def _key(self, column: Column, one: Condition) -> Json | _Said:
        numbers = []
        for value in one.values:
            number = self.scope.number(value) if isinstance(value, str) else None
            if number is None:
                raise Unsayable(one.field)
            numbers.append(number)
        if one.operator in ("=", "in"):
            leaves = [self._leaf(column, "equals", number) for number in numbers]
            return leaves[0] if len(leaves) == 1 else {"or": leaves}
        if one.operator in ("!=", "not in"):
            return {"and": [self._leaf(column, "does_not_equal", number) for number in numbers]}
        operator = {
            ">": "greater_than",
            "<": "less_than",
            ">=": "greater_than_or_equal_to",
            "<=": "less_than_or_equal_to",
        }[one.operator]
        return self._leaf(column, operator, numbers[0])

    # Dates.

    def _date(self, column: Column, one: Condition) -> Json:
        operator = _OPERATORS.get(one.operator)
        value = one.values[0]
        if operator is None or len(one.values) != 1:
            raise Unsayable(one.field)
        if isinstance(value, Function):
            return self._moment(column, one, value, operator)
        assert isinstance(value, str)
        day, whole = _day(value)
        if day is None:
            raise Unsayable(one.field)
        if operator == "equals" and column.type is not T.DATE:
            # In Jira the very minute: midnight, for a day.
            raise Unsayable(one.field)
        if not whole:
            self._whole_days = True
        elif column.type is not T.DATE or column.key == "resolutiondate":
            # After a day is after its midnight there, and once it is over here.
            operator = {"after": "on_or_after", "on_or_before": "before"}.get(operator, operator)
        return self._leaf(column, operator, day)

    def _moment(self, column: Column, one: Condition, value: Function, operator: str) -> Json:
        args = value.args
        away = 0
        if args:
            found = _AGO.fullmatch(args[0].strip())
            if found is None or found[3] != "d" or len(args) > 1:
                # Of a week or a month a unit is the week or the month itself.
                if not args[0].strip().lstrip("+-").isdigit() or value.name != "startofday":
                    raise Unsayable(value.name)
                away = int(args[0])
            else:
                away = int(found[2]) * (-1 if found[1] == "-" else 1)
        if value.name == "now" and not args:
            self._whole_days = column.type is not T.DATE or column.key == "resolutiondate"
            return self._leaf(column, operator, "today")
        if value.name in ("startofday", "endofday") and away in _RELATIVE:
            # The first moment of a day, or its last: which side of it the day itself is.
            first = value.name == "startofday"
            operator = {
                ("after", True): "on_or_after",
                ("on_or_after", True): "on_or_after",
                ("before", True): "before",
                ("on_or_before", True): "before",
                ("after", False): "after",
                ("on_or_after", False): "after",
                ("before", False): "on_or_before",
                ("on_or_before", False): "on_or_before",
            }.get((operator, first), "")
            if not operator:
                raise Unsayable(value.name)
            if column.type is T.DATE and column.key != "resolutiondate" and one.operator == "<=":
                operator = "on_or_before"
            return self._leaf(column, operator, _RELATIVE[away])
        period = {"startofmonth": "this_month", "startofyear": "this_year"}.get(value.name)
        # What was made or solved is never of later: since the first of the month is this month.
        past = column.key in ("created", "updated", "resolutiondate")
        if period and not args and past and one.operator in (">", ">="):
            return self._leaf(column, "is_within", period)
        raise Unsayable(value.name)


def _day(text: str) -> tuple[str | None, bool]:
    """A day of a filter from a date or from "-7d", and whether it is the same moment."""
    text = text.strip()
    found = _DAY.fullmatch(text)
    if found is not None:
        try:
            return date(*map(int, found.groups()[:3])).isoformat(), ":" not in text
        except ValueError:
            return None, True
    found = _AGO.fullmatch(text)
    if found is not None:
        days = int(found[2]) * (7 if found[3] == "w" else 1) * (-1 if found[1] == "-" else 1)
        return _RELATIVE.get(days), False
    return None, True


def board_view(
    board: Board, name: str, columns: Mapping[str, Column], translation: Translation | None
) -> View:
    """A board: a column for each status, in the order of its columns there."""
    status = columns["status"]
    order: dict[str, None] = {}
    joined = False
    for column in board.columns:
        found = [status.options[id] for id in column["status_ids"] if id in status.options]
        joined |= len(dict.fromkeys(found)) > 1
        order |= dict.fromkeys(found)
    every = [option["id"] for option in status.config["options"]]
    config: Json = {
        "group_by": status.id,
        "group_order": [*order, *(id for id in every if id not in order)],
        # Not on the board there either.
        "hidden_groups": [id for id in every if id not in order] if order else [],
    }
    code = "board.column_per_status" if joined else None
    if translation is None:
        code = "board.filter_left_out"
    else:
        if translation.filter is not None:
            config["filter"] = translation.filter
        if translation.sorts:
            config["sorts"] = translation.sorts
        if translation.code is not None:
            code = translation.code.replace("filter.", "board.")
        elif board.kind == "scrum" and code is None:
            # Jira shows there only the sprint that is going on.
            code = "board.all_sprints"
    return View(name, "board", config, code)
