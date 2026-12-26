"""Aggregates and drill-down memberships for a permission-scoped database query."""

import asyncio
import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import batched, product
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.compute import TOO_LARGE, Computer, RowData, aggregate, row_from
from syna.databases.formula import FormulaError, to_json
from syna.databases.properties import Property, PropertyType, Schema, invalid, is_empty
from syna.pages.models import Page

if TYPE_CHECKING:
    from syna.databases.query import Plan

T = PropertyType
DIMENSIONS = frozenset({T.SELECT, T.MULTI_SELECT, T.STATUS, T.PERSON, T.DATE, T.RELATION})
MEASURES = frozenset({T.NUMBER, T.FORMULA, T.ROLLUP})
ROW_LIMIT = 20_000
BUCKET_LIMIT = 5_000

ChartType = Literal["bar", "stacked", "line", "area", "donut", "number"]
Aggregation = Literal["count", "count_unique", "sum", "average", "median", "min", "max"]
type Measure = float | str | None


class ChartConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: ChartType = "bar"
    axis: str | None = None
    split: str | None = None
    date_bucket: Literal["day", "week", "month"] = "month"
    aggregation: Aggregation = "count"
    value: str | None = None
    running_total: bool = False
    comparison_date: str | None = None
    show_values: bool | None = None
    show_legend: bool = True


class ChartBucketKey(BaseModel):
    axis: str | None = None
    series: str | None = None


class ChartBucket(ChartBucketKey):
    axis_label: str | None = None
    series_label: str | None = None
    color: str | None = None
    value: int | float | None
    # A public chart can link to the rows already served by that same link.
    row_ids: list[uuid.UUID] | None = None


class ChartResult(BaseModel):
    config: ChartConfig
    buckets: list[ChartBucket]
    axis_name: str | None = None
    split_name: str | None = None
    # A row counted in several series of one stack, so the segments add up to more than its rows.
    split_overlaps: bool = False
    # A row counted in several categories of the axis, so the totals can exceed its rows.
    axis_overlaps: bool = False
    value_name: str | None = None
    number_format: str | None = None
    precision: int | None = None
    comparison_delta: int | float | None = None
    error: Literal["too_large", "invalid_property"] | None = None


@dataclass(slots=True)
class Calculation:
    chart: ChartResult
    total: int
    members: set[uuid.UUID] = field(default_factory=set)


def _calculation_error(config: ChartConfig, schema: Schema) -> str | None:
    axis = schema.get(config.axis) if config.axis else None
    if config.running_total and not (
        config.type in ("line", "area")
        and axis is not None
        and axis.type is T.DATE
        and config.aggregation in ("count", "sum")
    ):
        return "A running total needs a line or area chart with a date axis and a count or sum"
    if config.comparison_date is not None:
        prop = schema.get(config.comparison_date)
        if config.type != "number" or prop is None or prop.type is not T.DATE:
            return "A month comparison needs a number chart and a date property"
    return None


def clean_chart(raw: object, schema: Schema) -> dict:
    try:
        config = ChartConfig.model_validate(raw)
    except ValidationError as error:
        raise invalid("Invalid chart settings") from error
    for key, kinds in (("axis", DIMENSIONS), ("split", DIMENSIONS), ("value", MEASURES)):
        ref = getattr(config, key)
        if ref is not None and (schema.get(ref) is None or schema.get(ref).type not in kinds):
            raise invalid(f"The chart {key} must refer to a supported property")
    if config.split is not None and config.split == config.axis:
        raise invalid("The chart split must be a different property from its axis")
    if config.aggregation != "count" and config.value is None:
        raise invalid("The chart aggregation needs a number, formula or rollup property")
    if error := _calculation_error(config, schema):
        raise invalid(error)
    return config.model_dump()


# Stable key, reader-visible label and option color.
Dimension = tuple[str | None, str | None, str | None]
EMPTY: Dimension = (None, None, None)


async def _dimensions(
    computer: Computer, schema: Schema, row: RowData, prop: Property | None, interval: str
) -> Sequence[Dimension]:
    if prop is None:
        return [EMPTY]
    if prop.type is T.DATE:
        day = await computer.value(row, schema, prop)
        if day is None:
            return [EMPTY]
        if interval == "week":
            day -= timedelta(days=day.weekday())
        elif interval == "month":
            day = day.replace(day=1)
        key = day.isoformat()[:10]
        return [(key, None, None)]
    cell = await computer.cell(row, schema, prop)
    if prop.type is T.RELATION:
        return [(item["id"], item["title"], None) for item in cell] or [EMPTY]
    if prop.type is T.PERSON:
        keys = dict.fromkeys(cell)
        names = [(key, await computer.name(uuid.UUID(key)), None) for key in keys]
        return [item for item in names if item[1] is not None] or [EMPTY]
    keys = dict.fromkeys(cell) if prop.type is T.MULTI_SELECT else [cell]
    return [
        (option["id"], option["name"], option["color"])
        for key in keys
        if key is not None and (option := prop.option(key))
    ] or [EMPTY]


async def _measure(
    computer: Computer, schema: Schema, row: RowData, prop: Property | None, function: Aggregation
) -> Measure:
    if prop is None:
        return None
    try:
        value = await computer.value(row, schema, prop)
    except FormulaError as error:
        if error.code == TOO_LARGE:
            raise
        return None
    if function == "count_unique":
        if is_empty(value) or (isinstance(value, float) and not math.isfinite(value)):
            return None
        # Keep the displayed type and value, including lists, in the distinct key.
        return json.dumps(to_json(value))
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _dimension_order(dimension: Dimension, prop: Property | None) -> tuple:
    key, label, _ = dimension
    if key is None:
        return (1, 0, "", "")
    options = prop.options if prop is not None else []
    order = next((index for index, option in enumerate(options) if option["id"] == key), 0)
    return (0, order, (label or key).casefold(), key)


def _aggregate(function: Aggregation, values: list[Measure]) -> int | float | None:
    if function == "count":
        return len(values)
    if function == "count_unique":
        return len({value for value in values if value is not None})
    present = [value for value in values if isinstance(value, float)]
    if not present:
        return None
    try:
        return aggregate(function, present)
    except FormulaError:
        # A chart bucket with an unrepresentable result has no measure.
        return None


async def calculate(
    session: AsyncSession,
    compiled: "Plan",
    *,
    drill: ChartBucketKey | None = None,
    public: bool = False,
    track: bool = False,
) -> Calculation:
    """Use the same matching rows and the same reader for grouping, values and drill-down."""
    schema, computer = compiled.schema, compiled.computer
    config = ChartConfig.model_validate(compiled.config.get("chart") or {})
    # A split by the axis itself, saved before that was refused, splits nothing.
    if config.split is not None and config.split == config.axis:
        config = config.model_copy(update={"split": None})
    axis = schema.get(config.axis) if config.axis and config.type != "number" else None
    split = schema.get(config.split) if config.split and config.type == "stacked" else None
    value = schema.get(config.value) if config.value and config.aggregation != "count" else None
    result = ChartResult(
        config=config,
        buckets=[],
        axis_name=axis.name if axis else None,
        split_name=split.name if split else None,
        value_name=value.name if value else None,
    )
    if value and value.type is T.NUMBER and config.aggregation != "count_unique":
        result.number_format = value.config.get("format")
        result.precision = value.config.get("precision")
    matching = compiled.ordered() if public else compiled.stored()
    if not track:
        # One row past the limit is enough to know, without reading what the others hold.
        past = matching.with_only_columns(Page.id).order_by(None).offset(ROW_LIMIT).limit(1)
        if await session.scalar(past) is not None:
            result.error = "too_large"
            return Calculation(result, ROW_LIMIT + 1)
    records = (await session.execute(matching.limit(ROW_LIMIT + 1))).all()
    run = Calculation(result, len(records))
    rows = [row_from(record) for record in records] if track or run.total <= ROW_LIMIT else []
    if track:
        for row in rows:
            computer.consume(row)
    if run.total > ROW_LIMIT:
        result.error = "too_large"
        return run
    if (
        (config.type != "number" and config.axis and (axis is None or axis.type not in DIMENSIONS))
        or (
            config.type == "stacked"
            and config.split
            and (split is None or split.type not in DIMENSIONS)
        )
        or (config.aggregation != "count" and (value is None or value.type not in MEASURES))
        or _calculation_error(config, schema)
    ):
        result.error = "invalid_property"
        return run

    computer.remember(rows)
    labels: dict[tuple[str | None, str | None], tuple[Dimension, Dimension]] = {}
    values: dict[tuple[str | None, str | None], list[Measure]] = {}
    members: dict[tuple[str | None, str | None], set[uuid.UUID]] = {}
    if axis is None and split is None and drill is None:
        labels[None, None] = (EMPTY, EMPTY)
        values[None, None] = []
    compare_on = schema.get(config.comparison_date) if config.comparison_date else None
    month = computer.now.date().replace(day=1)
    previous_month = (month - timedelta(days=1)).replace(day=1)
    months: dict[date, list[Measure]] = {month: [], previous_month: []}
    try:
        dimensions = [prop for prop in (axis, split) if prop is not None]
        for batch in batched(rows, 100):
            await computer.prepare(batch, schema, properties=dimensions)
            for row in batch:
                categories = await _dimensions(computer, schema, row, axis, config.date_bucket)
                if config.running_total and categories == [EMPTY]:
                    continue
                if len(dict.fromkeys(categories)) > 1:
                    result.axis_overlaps = True
                series = await _dimensions(computer, schema, row, split, config.date_bucket)
                if len(dict.fromkeys(series)) > 1:
                    result.split_overlaps = True
                computer.charge(len(categories) * len(series))
                measure = (
                    await _measure(computer, schema, row, value, config.aggregation)
                    if drill is None
                    else None
                )
                if compare_on is not None and drill is None:
                    day = await computer.value(row, schema, compare_on)
                    if day is not None and (period := date(day.year, day.month, 1)) in months:
                        months[period].append(measure)
                for x, group in product(dict.fromkeys(categories), dict.fromkeys(series)):
                    key = (x[0], group[0])
                    if drill is not None:
                        if key == (drill.axis, drill.series) or (
                            config.running_total
                            and x[0] is not None
                            and drill.axis is not None
                            and x[0] <= drill.axis
                            and drill.series is None
                        ):
                            run.members.add(row.id)
                        continue
                    labels[key] = (x, group)
                    values.setdefault(key, []).append(measure)
                    if public:
                        members.setdefault(key, set()).add(row.id)
                    if len(labels) > BUCKET_LIMIT:
                        result.error = "too_large"
                        return run
            await asyncio.sleep(0)
    except FormulaError as error:
        if error.code != TOO_LARGE:
            raise
        result.error = "too_large"
        run.members.clear()
        return run
    if drill is not None:
        return run

    cumulative: int | float | None = None
    cumulative_members: set[uuid.UUID] = set()
    row_order = {row.id: index for index, row in enumerate(rows)} if public else {}
    for key in sorted(
        labels,
        key=lambda key: (
            _dimension_order(labels[key][0], axis),
            _dimension_order(labels[key][1], split),
        ),
    ):
        x, group = labels[key]
        amount = _aggregate(config.aggregation, values[key])
        member_ids = members.get(key, set())
        if config.running_total:
            if amount is not None:
                cumulative = (cumulative or 0) + amount
            amount = cumulative if cumulative is not None and math.isfinite(cumulative) else None
            if public:
                cumulative_members.update(member_ids)
                member_ids = cumulative_members
                if len(member_ids) > computer.budget:
                    result.buckets.clear()
                    result.error = "too_large"
                    return run
                computer.charge(len(member_ids))
        result.buckets.append(
            ChartBucket(
                axis=key[0],
                series=key[1],
                axis_label=x[1],
                series_label=group[1],
                color=group[2] if split else x[2],
                value=amount,
                row_ids=sorted(member_ids, key=row_order.__getitem__) if public else None,
            )
        )
    if compare_on is not None:
        current = _aggregate(config.aggregation, months[month])
        previous = _aggregate(config.aggregation, months[previous_month])
        if (
            current is not None
            and previous is not None
            and math.isfinite(delta := current - previous)
        ):
            result.comparison_delta = delta
    return run
