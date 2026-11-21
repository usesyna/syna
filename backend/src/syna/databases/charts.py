"""Aggregates and drill-down memberships for a permission-scoped database query."""

import asyncio
import math
import uuid
from collections.abc import Sequence
from datetime import timedelta
from itertools import batched, product
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.compute import TOO_LARGE, Computer, RowData, aggregate, row_from
from syna.databases.formula import FormulaError
from syna.databases.properties import Property, PropertyType, Schema, invalid

if TYPE_CHECKING:
    from syna.databases.query import Plan

T = PropertyType
DIMENSIONS = frozenset({T.SELECT, T.STATUS, T.PERSON, T.DATE, T.RELATION})
MEASURES = frozenset({T.NUMBER, T.FORMULA, T.ROLLUP})
ROW_LIMIT = 20_000
BUCKET_LIMIT = 5_000

ChartType = Literal["bar", "stacked", "line", "area", "donut", "number"]


class ChartConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: ChartType = "bar"
    axis: str | None = None
    split: str | None = None
    date_bucket: Literal["day", "week", "month"] = "month"
    aggregation: Literal["count", "sum", "average", "min", "max"] = "count"
    value: str | None = None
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
    value_name: str | None = None
    number_format: str | None = None
    precision: int | None = None
    error: Literal["too_large", "invalid_property"] | None = None


def clean_chart(raw: object, schema: Schema) -> dict:
    try:
        config = ChartConfig.model_validate(raw)
    except ValidationError as error:
        raise invalid("Invalid chart settings") from error
    for key, kinds in (("axis", DIMENSIONS), ("split", DIMENSIONS), ("value", MEASURES)):
        ref = getattr(config, key)
        if ref is not None and (schema.get(ref) is None or schema.get(ref).type not in kinds):
            raise invalid(f"The chart {key} must refer to a supported property")
    if config.aggregation != "count" and config.value is None:
        raise invalid("The chart aggregation needs a number, formula or rollup property")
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
    option = prop.option(cell) if cell is not None else None
    return [(option["id"], option["name"], option["color"])] if option else [EMPTY]


async def _number(
    computer: Computer, schema: Schema, row: RowData, prop: Property | None
) -> float | None:
    if prop is None:
        return None
    try:
        value = await computer.value(row, schema, prop)
    except FormulaError as error:
        if error.code == TOO_LARGE:
            raise
        return None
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


async def calculate(
    session: AsyncSession,
    compiled: "Plan",
    *,
    drill: ChartBucketKey | None = None,
    public: bool = False,
) -> tuple[ChartResult, set[uuid.UUID]]:
    """Use the same matching rows and the same reader for grouping, values and drill-down."""
    schema, computer = compiled.schema, compiled.computer
    config = ChartConfig.model_validate(compiled.config.get("chart") or {})
    axis = schema.get(config.axis) if config.axis and config.type != "number" else None
    split = schema.get(config.split) if config.split and config.type == "stacked" else None
    value = schema.get(config.value) if config.value and config.aggregation != "count" else None
    result = ChartResult(
        config=config,
        buckets=[],
        axis_name=axis.name if axis else None,
        split_name=split.name if split else None,
        value_name=value.name if value else None,
        number_format=value.config.get("format") if value and value.type is T.NUMBER else None,
        precision=value.config.get("precision") if value and value.type is T.NUMBER else None,
    )
    if (
        (config.type != "number" and config.axis and (axis is None or axis.type not in DIMENSIONS))
        or (
            config.type == "stacked"
            and config.split
            and (split is None or split.type not in DIMENSIONS)
        )
        or (config.aggregation != "count" and (value is None or value.type not in MEASURES))
    ):
        result.error = "invalid_property"
        return result, set()
    records = (await session.execute(compiled.matching.limit(ROW_LIMIT + 1))).all()
    if len(records) > ROW_LIMIT:
        result.error = "too_large"
        return result, set()

    rows = [row_from(record) for record in records]
    computer.remember(rows)
    labels: dict[tuple[str | None, str | None], tuple[Dimension, Dimension]] = {}
    values: dict[tuple[str | None, str | None], list[float | None]] = {}
    members: dict[tuple[str | None, str | None], set[uuid.UUID]] = {}
    if axis is None and split is None and drill is None:
        labels[None, None] = (EMPTY, EMPTY)
        values[None, None] = []
    try:
        dimensions = [prop for prop in (axis, split) if prop is not None]
        for batch in batched(rows, 100):
            await computer.prepare(batch, schema, properties=dimensions)
            for row in batch:
                categories = await _dimensions(computer, schema, row, axis, config.date_bucket)
                series = await _dimensions(computer, schema, row, split, config.date_bucket)
                computer.charge(len(categories) * len(series))
                number = await _number(computer, schema, row, value) if drill is None else None
                for x, group in product(dict.fromkeys(categories), dict.fromkeys(series)):
                    key = (x[0], group[0])
                    if drill is not None:
                        if key == (drill.axis, drill.series):
                            members.setdefault(key, set()).add(row.id)
                        continue
                    labels[key] = (x, group)
                    values.setdefault(key, []).append(number)
                    if public:
                        members.setdefault(key, set()).add(row.id)
                    if len(labels) > BUCKET_LIMIT:
                        result.error = "too_large"
                        return result, set()
            await asyncio.sleep(0)
    except FormulaError as error:
        if error.code != TOO_LARGE:
            raise
        result.error = "too_large"
        return result, set()
    if drill is not None:
        return result, members.get((drill.axis, drill.series), set())

    for key in sorted(
        labels,
        key=lambda key: (
            _dimension_order(labels[key][0], axis),
            _dimension_order(labels[key][1], split),
        ),
    ):
        x, group = labels[key]
        numbers = values[key]
        present = [number for number in numbers if number is not None]
        amount = (
            len(numbers)
            if value is None
            else (aggregate(config.aggregation, present) if present else None)
        )
        if amount is not None and not math.isfinite(amount):
            amount = None
        result.buckets.append(
            ChartBucket(
                axis=key[0],
                series=key[1],
                axis_label=x[1],
                series_label=group[1],
                color=group[2] if split else x[2],
                value=amount,
                row_ids=sorted(members.get(key, ())) if public else None,
            )
        )
    return result, set()
