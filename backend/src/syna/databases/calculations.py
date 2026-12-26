"""Calculations under the columns of a view: counts, sums, averages, dates.

A view stores ``calculations``, ``{property id: function}``; a request may pass
its own (to try one before saving it). The results are computed over the rows
the view matches for the caller (``query.plan``: only rows the caller can read)
and over the values the caller can read: the cells are read through a
:class:`~syna.databases.compute.Computer`, so a relation, a rollup or a formula
only ever uses readable related rows, and what it spends is charged to the same
budget as every other computed cell. Nothing in a result tells a row the caller
cannot read from one that does not exist.

A calculation that would take too much is never answered with a partial number:
its ``error`` is the ``too_large`` code of computed cells and its value is null.
That is the case of a budget spent by formulas and rollups, and of a view that
matches more than :data:`CALCULATION_ROW_LIMIT` rows.

Grouped views
-------------
When the view is grouped (or the request names ``group_by``), the answer lists
the groups of the query (:func:`~syna.databases.query.groups_of`: key, count of
readable rows, hidden) and, for each, the same calculations over the rows of
the group. A row of a multi-select, person or relation property counts in each of its
groups, as in the group counts.

Functions
---------
Every property: ``count`` (rows), ``count_values`` (rows with a value),
``count_unique`` (different values, or different items of a list),
``count_empty``, ``percent_empty`` and ``percent_not_empty`` (0 to 100, two
decimals; null when there are no rows). An unchecked checkbox is empty.
Numbers (``number``, ``unique_id``): ``sum``, ``average``, ``median``, ``min``,
``max``, ``range``. Dates (``date``, ``created_time``, ``last_edited_time``,
for ``date`` the start): ``earliest``, ``latest``, ``range`` (days). Formulas
and rollups take all of them: one that does not fit the values the property
gives is an ``error`` with the code ``not_applicable``.
"""

import asyncio
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, tzinfo
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import formula
from syna.databases.access import DatabaseAccess
from syna.databases.compute import TOO_LARGE, Computer, RowData, Used, fitting_value, row_from
from syna.databases.formula import FormulaError
from syna.databases.properties import COMPUTED, Property, PropertyType, Schema, invalid
from syna.databases.query import QuerySpec, dates_by_of, groups_of, plan, value_key
from syna.permissions import Principal

T = PropertyType
CALCULATION_ROW_LIMIT = 20_000
# Rows looked at between two chances for other requests to run.
YIELD_EVERY = 500
NOT_APPLICABLE = "not_applicable"
GENERIC = (
    "count",
    "count_values",
    "count_unique",
    "count_empty",
    "percent_empty",
    "percent_not_empty",
)
NUMERIC = ("sum", "average", "median", "min", "max", "range")
TEMPORAL = ("earliest", "latest", "range")
_NUMBER_TYPES = frozenset({T.NUMBER, T.UNIQUE_ID})
_DATE_TYPES = frozenset({T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
# Properties whose items are compared by id, not by the name a reader sees.
_ID_TYPES = frozenset(
    {
        T.SELECT,
        T.STATUS,
        T.MULTI_SELECT,
        T.PERSON,
        T.FILES,
        T.RELATION,
        T.PAGE,
        T.MENTION,
        T.SUB_PAGES,
        T.PULL_REQUESTS,
        T.CREATED_BY,
        T.LAST_EDITED_BY,
    }
)


# Those whose cell lists objects.
_LISTED = (T.FILES, T.RELATION, T.PAGE, T.MENTION, T.SUB_PAGES, T.PULL_REQUESTS)


def functions_for(kind: PropertyType) -> tuple[str, ...]:
    """The calculations that fit a property type."""
    if kind in COMPUTED:
        return (*GENERIC, *dict.fromkeys((*NUMERIC, *TEMPORAL)))
    if kind in _NUMBER_TYPES:
        return (*GENERIC, *NUMERIC)
    if kind in _DATE_TYPES:
        return (*GENERIC, *TEMPORAL)
    return GENERIC


def clean_calculations(raw: Any, schema: Schema) -> dict[str, str]:
    """``{property id: function}`` checked against the schema; ``"none"`` removes one."""
    if not isinstance(raw, Mapping):
        raise invalid("calculations maps properties to a function")
    cleaned: dict[str, str] = {}
    for key, function in raw.items():
        prop = schema.get(str(key))
        if prop is None:
            raise invalid("A calculation refers to an unknown property")
        if function in (None, "none"):
            continue
        if function not in functions_for(prop.type):
            raise invalid(
                f"{prop.name}: calculations are none, {', '.join(functions_for(prop.type))}"
            )
        cleaned[prop.id] = function
    return cleaned


def _usable(saved: Any, schema: Schema) -> dict[str, str]:
    """The saved calculations that still apply: a property deleted or retyped since is skipped."""
    usable: dict[str, str] = {}
    for key, function in (saved or {}).items():
        prop = schema.get(key)
        if prop is not None and function in functions_for(prop.type):
            usable[prop.id] = function
    return usable


# --- Values -----------------------------------------------------------------


class _Failed(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message


def _too_large() -> _Failed:
    return _Failed(TOO_LARGE, "Too large to compute")


async def _value(computer: Computer, schema: Schema, row: RowData, prop: Property) -> Any:
    """What a reader sees in a cell, ready to count: ids for references, else the value."""
    if prop.type in COMPUTED:
        try:
            return await computer.value(row, schema, prop)
        except FormulaError as error:
            if error.code == TOO_LARGE:
                raise _too_large() from error
            return None
    if prop.type in _ID_TYPES:
        cell = await computer.cell(row, schema, prop)
        if prop.type in _LISTED:
            return [item["id"] for item in cell]
        return cell
    return await computer.value(row, schema, prop)


def _empty(prop: Property, value: Any) -> bool:
    if prop.type is T.CHECKBOX:
        return value is not True
    return value is None or value == "" or value == []


def _hashable(value: Any) -> Any:
    """A key that tells values apart like formulas do: true is not 1, and a day is its
    midnight in UTC, in lists too."""
    if isinstance(value, list):
        return ("list", tuple(_hashable(item) for item in value))
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, date):
        return ("date", formula.as_datetime(value))
    return value


def _percent(part: int, total: int) -> float | None:
    return round(100 * part / total, 2) if total else None


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _calculate(function: str, prop: Property, values: Sequence[Any]) -> Any:
    """One calculation over the values of the rows; raises :class:`_Failed`."""
    total = len(values)
    present = [value for value in values if not _empty(prop, value)]
    if function == "count":
        return total
    if function == "count_values":
        return len(present)
    if function == "count_empty":
        return total - len(present)
    if function == "percent_empty":
        return _percent(total - len(present), total)
    if function == "percent_not_empty":
        return _percent(len(present), total)
    if function == "count_unique":
        items = (
            item for value in present for item in (value if isinstance(value, list) else [value])
        )
        return len({_hashable(item) for item in items})
    if all(_is_number(value) for value in present) and function in NUMERIC:
        numbers = [float(value) for value in present]
        if function == "sum":
            return sum(numbers)
        if not numbers:
            return None
        return {
            "average": lambda: sum(numbers) / len(numbers),
            "median": lambda: statistics.median(numbers),
            "min": lambda: min(numbers),
            "max": lambda: max(numbers),
            "range": lambda: max(numbers) - min(numbers),
        }[function]()
    if all(isinstance(value, date) for value in present) and function in TEMPORAL:
        if not present:
            return None
        first = min(present, key=formula.as_datetime)
        last = max(present, key=formula.as_datetime)
        if function == "range":
            return round((formula.as_datetime(last) - formula.as_datetime(first)).days, 2)
        return first if function == "earliest" else last
    raise _Failed(
        NOT_APPLICABLE,
        "This calculation needs numbers"
        if function in NUMERIC and function != "range"
        else "This calculation needs numbers or dates",
    )


def _result(function: str, prop: Property, values: Sequence[Any] | None) -> dict[str, Any]:
    """One entry of the answer; ``values`` is None when computing them was too much."""
    out: dict[str, Any] = {
        "property": prop.id,
        "function": function,
        "value": None,
        "error": None,
        "code": None,
    }
    try:
        if values is None:
            raise _too_large()
        out["value"] = formula.json_value(_calculate(function, prop, values))
    except _Failed as failed:
        out["error"], out["code"] = failed.message, failed.code
    return out


# --- Running ----------------------------------------------------------------


@dataclass
class CalculationResult:
    total: int
    results: list[dict[str, Any]]
    groups: list[dict[str, Any]] | None = None
    filter_revision: int | None = None


def _group_keys(prop: Property, row: RowData, dates_by: str, zone: tzinfo) -> set[str | None]:
    """The groups a row is in, by the same rule as the group counts."""
    if prop.type in (T.CREATED_TIME, T.LAST_EDITED_TIME):
        moment = row.created_at if prop.type is T.CREATED_TIME else row.updated_at
        return {value_key(prop, moment, dates_by, zone)}
    if prop.type in (T.CHECKBOX, T.NUMBER, T.TEXT, T.DATE):
        return {value_key(prop, fitting_value(row, prop), dates_by, zone)}
    stored = fitting_value(row, prop)
    if prop.type in (T.SELECT, T.STATUS):
        return {stored}
    return set(stored or []) or {None}


async def _breathe(index: int) -> None:
    """Let other requests run every so often: a calculation is plain Python work."""
    if index % YIELD_EVERY == YIELD_EVERY - 1:
        await asyncio.sleep(0)


async def _memberships(
    computer: Computer,
    prop: Property,
    groups: Sequence[Mapping[str, Any]],
    loaded: list[RowData],
    dates_by: str,
    zone: tzinfo,
) -> list[list[int]] | None:
    """For each group, the positions in ``loaded`` of its rows; None when it is too much.

    Each row's groups are read once, and every membership is charged to the budget
    of the computer, like the cells it computes.
    """
    index = {group["key"]: number for number, group in enumerate(groups)}
    positions: list[list[int]] = [[] for _ in groups]
    try:
        for position, row in enumerate(loaded):
            if prop.type is T.RELATION:
                keys = {str(item.id) for item in await computer.related(row, prop)} or {None}
            else:
                keys = _group_keys(prop, row, dates_by, zone)
            computer.charge(len(keys))
            for key in keys:
                number = index.get(key)
                if number is not None:
                    positions[number].append(position)
            await _breathe(position)
    except FormulaError:
        return None
    return positions


async def _group_values(
    computer: Computer, values: list[Any] | None, positions: list[int]
) -> list[Any] | None:
    """The values of a group's rows, charged to the budget; None when it is too much."""
    if values is None:
        return None
    try:
        computer.charge(len(positions) + 1)
    except FormulaError:
        return None
    picked = []
    for count, position in enumerate(positions):
        picked.append(values[position])
        await _breathe(count)
    return picked


async def calculate(
    session: AsyncSession,
    principal: Principal,
    found: DatabaseAccess,
    spec: QuerySpec,
    calculations: Mapping[str, str] | None = None,
    *,
    used: Used | None = None,
) -> CalculationResult:
    """The calculations of a view (or the ``calculations`` given) over the rows it matches.

    Like a query, only over rows the caller can read, with the view's filter
    (and ``spec.filter``, see :class:`~syna.databases.query.QuerySpec`). ``used``
    receives the rows it was made from, as :func:`~syna.databases.query.query` does.
    """
    compiled = await plan(session, principal, found, spec, track=used is not None)
    schema, computer = compiled.schema, compiled.computer
    if used is not None:
        await used.count(session, compiled.matching)
    chosen = (
        clean_calculations(calculations, schema)
        if calculations is not None
        else _usable(compiled.config.get("calculations"), schema)
    )
    total = await session.scalar(select(func.count()).select_from(compiled.matching.subquery()))
    groups = None
    if compiled.group_prop is not None:
        groups = await groups_of(
            session,
            computer,
            compiled.stored(),
            compiled.group_prop,
            compiled.config,
            compiled.zone,
        )
    props = [prop for prop in schema.active if prop.id in chosen]
    results: list[dict[str, Any]] = []
    for group in groups or []:
        group["results"] = []
    if not props:
        if used is not None:
            used.take(computer)
        return CalculationResult(total or 0, results, groups, compiled.filter_revision)

    too_many = (total or 0) > CALCULATION_ROW_LIMIT
    loaded: list[RowData] = []
    if not too_many:
        # Read with the total above, unless rows came in between.
        records = (await session.execute(compiled.stored().limit(CALCULATION_ROW_LIMIT + 1))).all()
        too_many = len(records) > CALCULATION_ROW_LIMIT
    if not too_many:
        loaded = [row_from(record) for record in records]
        computer.remember(loaded)
        await computer.prepare(loaded, schema)
    # For each group, the positions in ``loaded`` of its rows (None: too much to group).
    positions: list[list[int]] | None = [[] for _ in groups or []]
    if groups and compiled.group_prop is not None and not too_many:
        positions = await _memberships(
            computer,
            compiled.group_prop,
            groups,
            loaded,
            dates_by_of(compiled.config),
            compiled.zone,
        )
    for prop in props:
        values: list[Any] | None = None
        if not too_many:
            try:
                values = []
                for count, row in enumerate(loaded):
                    values.append(await _value(computer, schema, row, prop))
                    await _breathe(count)
            except _Failed:
                values = None
        function = chosen[prop.id]
        results.append(_result(function, prop, values))
        await asyncio.sleep(0)
        for number, group in enumerate(groups or []):
            picked = (
                None
                if positions is None
                else await _group_values(computer, values, positions[number])
            )
            group["results"].append(_result(function, prop, picked))
    if used is not None:
        used.take(computer)
    return CalculationResult(total or 0, results, groups, compiled.filter_revision)
