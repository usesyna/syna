"""Read-only database projections. Saved views only see confirmed rows and public cells."""

import uuid
from collections import OrderedDict, defaultdict
from collections.abc import AsyncIterator, Iterable
from contextlib import aclosing
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases import query
from syna.databases.access import Reader
from syna.databases.compute import (
    Computer,
    RowData,
    aggregate,
    fitting_value,
    output_size,
    row_from,
    rows_select,
)
from syna.databases.formula import FormulaError, Value, format_value
from syna.databases.models import Database, DatabaseView
from syna.databases.properties import OPTION_TYPES, Property, Schema
from syna.databases.properties import PropertyType as T
from syna.pages.models import Page
from syna.sites import render
from syna.sites.schemas import (
    SiteCell,
    SiteColumn,
    SiteGroup,
    SitePreviewDatabase,
    SiteRow,
    SiteRowDetail,
    SiteView,
    SiteViewDefinition,
)
from syna.sites.scope import OpenSite

LAYOUTS = ("table", "board", "list")
_SCALARS = frozenset({T.TITLE, T.TEXT, T.NUMBER, T.CHECKBOX, T.DATE, T.PHONE})
_FILTERS = _SCALARS | OPTION_TYPES
ROW_DETAIL_VIEW_LIMIT = 32
ROLLUP_CACHE_SIZE = 1024
ROLLUP_DISPLAY_VALUES = 5
ROLLUP_DISPLAY_LENGTH = 160
ROLLUP_SEARCH_VALUES = 50
ROLLUP_SEARCH_LENGTH = 4_000


def _columns(schema: Schema, config: dict) -> list[Property]:
    order = config.get("visible_properties")
    return (
        schema.active
        if order is None
        else [prop for key in order if (prop := schema.get(key)) is not None]
    )


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _text(value: Any) -> str:
    if isinstance(value, dict):
        return " - ".join(str(value[key]) for key in ("start", "end", "date") if value.get(key))
    if isinstance(value, bool):
        return "✓" if value else "—"
    return str(value) if value is not None else ""


def _option(prop: Property, value: Any) -> str:
    option = prop.option(value)
    return option["name"] if option else ""


def _short_display(value: Value) -> str:
    text = format_value(value)
    if len(text) > ROLLUP_DISPLAY_LENGTH:
        return text[: ROLLUP_DISPLAY_LENGTH - 1] + "…"
    return text


def _search_values(values: Iterable[Value]) -> list[str]:
    remaining = ROLLUP_SEARCH_LENGTH
    shown = []
    for value in islice(values, ROLLUP_SEARCH_VALUES):
        text = format_value(value)[:remaining]
        shown.append(text)
        remaining -= len(text) + 2  # Include the separator before the next value.
        if remaining <= 0:
            break
    return shown


def _rollup_partial(function: str, value: Value, *, for_search: bool) -> Value:
    if function in ("count_unique", "show_original"):
        present = aggregate("show_original", [value])
        assert isinstance(present, list)
        if function == "count_unique":
            return list(
                {
                    sha256(item.encode()).digest() if isinstance(item, str) else item
                    for item in present
                }
            )
        if for_search:
            return _search_values(present)
        return [_short_display(item) for item in present[: ROLLUP_DISPLAY_VALUES + 1]]
    if function == "percent_checked":
        if not isinstance(value, bool):
            raise FormulaError("Percent checked needs a checkbox")
        return value
    return aggregate(function, [value])


class Cells:
    def __init__(
        self, session: AsyncSession, opened: OpenSite, *, for_search: bool = False
    ) -> None:
        self.session = session
        self.opened = opened
        self.for_search = for_search
        self.reader = Reader(
            project_id=opened.site.project_id,
            level_rank=opened.site.level_rank,
            published_pages=opened.entries.keys(),
        )
        self.eligible: dict[uuid.UUID, tuple[Schema | None, set[str]]] = {}
        self.computer = Computer(session, self.reader)
        # One compact contribution per rollup property and target row.
        self.rollup_cache: OrderedDict[tuple[uuid.UUID, str, uuid.UUID], Value] = OrderedDict()

    def targets(
        self, row: RowData, relation: Property
    ) -> tuple[uuid.UUID | None, list[uuid.UUID], bool]:
        target_db = _uuid(relation.config.get("database_id"))
        database = self.opened.entries.get(target_db)
        if database is None or database.node.kind != "database":
            return None, [], True
        raw = fitting_value(row, relation) or []
        targets = [_uuid(value) for value in raw]
        shown = [
            target
            for target in targets
            if (entry := self.opened.entries.get(target))
            and entry.node.kind == "row"
            and entry.node.parent_id == target_db
        ]
        return target_db, shown, len(shown) != len(targets)

    async def rollup(self, row: RowData, prop: Property, columns: dict[str, Property]) -> SiteCell:
        try:
            self.computer.charge(1)
            return await self._rollup(row, prop, columns)
        except FormulaError:
            return SiteCell(placeholder=True)

    async def _rollup(self, row: RowData, prop: Property, columns: dict[str, Property]) -> SiteCell:
        hidden = SiteCell(placeholder=True)
        relation = columns.get(prop.config.get("relation_property_id") or "")
        if relation is None or relation.type != T.RELATION:
            return hidden
        target_db, targets, restricted = self.targets(row, relation)
        self.computer.charge(len(targets))
        if restricted or target_db is None:
            return hidden
        if target_db not in self.eligible:
            _, schemas, views = await _definitions(self.session, self.opened, {target_db})
            column_sets = [{prop.id for prop in view.columns} for view in views.get(target_db, [])]
            self.eligible[target_db] = (
                schemas.get(target_db),
                set.intersection(*column_sets) if column_sets else set(),
            )
        target_schema, eligible = self.eligible[target_db]
        if target_schema is None:
            return hidden
        target = target_schema.get(prop.config.get("target_property_id") or "")
        if target is None or target.id not in eligible or target.type not in _FILTERS:
            return hidden
        function = prop.config.get("function", "count")
        if function == "count":
            # The confirmed tree already checked every target's parent, kind and access.
            return SiteCell(text=format_value(float(len(targets))))
        values = await self._target_values(
            row.database_id, prop.id, function, target_db, target, targets
        )
        if values is None:
            return hidden
        self.computer.charge(sum(len(value) for value in values if isinstance(value, list)))
        if function == "show_original":
            items = (item for part in values if isinstance(part, list) for item in part)
            if self.for_search:
                return SiteCell(text=format_value(_search_values(items)))
            shown = list(islice(items, ROLLUP_DISPLAY_VALUES + 1))
            if len(shown) > ROLLUP_DISPLAY_VALUES:
                shown[-1] = "…"
            return SiteCell(text=format_value(shown))
        value = aggregate("sum" if function == "count_values" else function, values)
        return SiteCell(text=format_value(value))

    async def _target_values(
        self,
        source: uuid.UUID,
        rollup_id: str,
        function: str,
        database: uuid.UUID,
        prop: Property,
        targets: list[uuid.UUID],
    ) -> list[Value] | None:
        ids = set(targets)
        cache = self.rollup_cache
        values = {
            key: cache[source, rollup_id, key] for key in ids if (source, rollup_id, key) in cache
        }
        missing = ids - values.keys()
        if prop.type == T.TITLE:
            for key in missing:
                values[key] = _rollup_partial(
                    function, self.opened.entries[key].node.title, for_search=self.for_search
                )
        elif missing:
            records = await self.session.stream(
                rows_select(prop.id).where(
                    Page.id.in_(missing),
                    Page.parent_id == database,
                    Page.trashed_at.is_(None),
                    self.reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
                ),
                execution_options={"yield_per": 1},
            )
            try:
                async for record in records:
                    # These properties are stored scalars and options. Converting
                    # directly avoids the computer's consumed-row tracking.
                    value = await self.computer._stored_value(row_from(record), prop)
                    items = len(value) if isinstance(value, list) else 1
                    self.computer.charge(items + output_size(value) // 64)
                    values[record.id] = _rollup_partial(function, value, for_search=self.for_search)
            finally:
                await records.close()
        if len(values) != len(ids):
            return None
        for key in targets:
            cache_key = (source, rollup_id, key)
            cache[cache_key] = values[key]
            cache.move_to_end(cache_key)
            if len(cache) > ROLLUP_CACHE_SIZE:
                cache.popitem(last=False)
        return [values[key] for key in targets]

    async def cell(
        self, row: RowData, prop: Property, columns: dict[str, Property]
    ) -> list[SiteCell]:
        kind = prop.type
        if kind == T.TITLE:
            return [SiteCell(text=row.title, target=row.id)]
        if kind == T.RELATION:
            _, targets, restricted = self.targets(row, prop)
            cells = [
                SiteCell(text=self.opened.entries[target].node.title, target=target)
                for target in targets
            ]
            return [*cells, SiteCell(placeholder=True)] if restricted else cells
        if kind == T.ROLLUP:
            return [await self.rollup(row, prop, columns)]
        value = fitting_value(row, prop)
        if kind in OPTION_TYPES:
            keys = (value or []) if kind == T.MULTI_SELECT else [value]
            return [
                SiteCell(
                    text=option["name"],
                    color=option.get("color"),
                    status_group=option.get("group") if kind is T.STATUS else None,
                )
                for key in keys
                if (option := prop.option(key)) and option["name"]
            ]
        if kind == T.URL and value:
            target = render.url_target(value, self.opened.site.slug, self.opened.entries.keys())
            return (
                [SiteCell(text=self.opened.entries[target].node.title, target=target)]
                if target
                else [SiteCell(placeholder=True)]
            )
        if kind == T.SUB_PAGES:
            return [
                SiteCell(text=entry.node.title, target=entry.node.id)
                for entry in self.opened.entries.values()
                if entry.node.parent_id == row.id
            ]
        if kind in _SCALARS:
            return [SiteCell(text=_text(value))]
        # Formula inputs, person names and attachment metadata can come from outside the site.
        return (
            [SiteCell(placeholder=True)]
            if value or kind in (T.FORMULA, T.CREATED_BY, T.LAST_EDITED_BY)
            else []
        )


@dataclass(slots=True)
class View:
    definition: SiteViewDefinition
    config: dict[str, Any]
    columns: list[Property]


async def _definitions(
    session: AsyncSession,
    opened: OpenSite,
    database_ids: set[uuid.UUID] | None = None,
) -> tuple[dict[uuid.UUID, Database], dict[uuid.UUID, Schema], dict[uuid.UUID, list[View]]]:
    ids = {
        key
        for key in (opened.entries if database_ids is None else database_ids)
        if (entry := opened.entries.get(key)) and entry.node.kind == "database"
    }
    if not ids:
        return {}, {}, {}
    records = await session.scalars(select(Database).where(Database.id.in_(ids)))
    databases = {database.id: database for database in records}
    schemas = {key: Schema(database.properties) for key, database in databases.items()}
    saved: dict[uuid.UUID, list[DatabaseView]] = defaultdict(list)
    for view in await session.scalars(
        select(DatabaseView)
        .where(DatabaseView.database_id.in_(ids), DatabaseView.deleted_at.is_(None))
        .order_by(DatabaseView.position, DatabaseView.created_at, DatabaseView.id)
    ):
        if view.layout in LAYOUTS:
            saved[view.database_id].append(view)
    confirmed = opened.site.confirmed["views"] if opened.site.published_at is not None else None
    views: dict[uuid.UUID, list[View]] = {}
    for key, schema in schemas.items():
        views[key] = []
        allowed = confirmed.get(str(key), {}) if confirmed is not None else None
        for view in saved[key] or [None]:
            view_key = str(view.id) if view else "default"
            if allowed is not None and view_key not in allowed:
                continue
            config = view.active_config if view else {"visible_properties": ["title"]}
            props = _columns(schema, config)
            if allowed is not None:
                props = [prop for prop in props if prop.id in allowed[view_key]]
            definition = SiteViewDefinition(
                id=view.id if view else None,
                name=view.name if view else None,
                layout=view.layout if view else "table",
                columns=[
                    SiteColumn(
                        id=prop.id,
                        name=prop.name,
                        type=prop.type,
                        date_format=prop.config.get("date_format") if prop.type is T.DATE else None,
                        time_format=prop.config.get("time_format") if prop.type is T.DATE else None,
                        width=config.get("property_widths", {}).get(prop.id),
                        wrap_limit=config.get("property_wrap_limits", {}).get(
                            prop.id, "all" if config.get("wrap_cells") else None
                        ),
                    )
                    for prop in props
                ],
            )
            views[key].append(View(definition, config, props))
    return databases, schemas, views


async def preview_views(session: AsyncSession, opened: OpenSite) -> list[SitePreviewDatabase]:
    _, _, definitions = await _definitions(session, opened)
    return [
        SitePreviewDatabase(
            id=key,
            title=entry.node.title,
            views=[view.definition for view in definitions[key]],
        )
        for key, entry in opened.entries.items()
        if key in definitions
    ]


async def views_for(
    session: AsyncSession, opened: OpenSite, database_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[SiteView]]:
    databases, schemas, views = await _definitions(session, opened, database_ids)
    renderer = Cells(session, opened)
    return {
        key: [await _view(renderer, databases[key], schemas[key], view) for view in views[key]]
        for key in database_ids & databases.keys()
    }


async def row_detail(
    session: AsyncSession, opened: OpenSite, row_id: uuid.UUID, database_id: uuid.UUID
) -> SiteRowDetail | None:
    databases, schemas, views = await _definitions(session, opened, {database_id})
    renderer = Cells(session, opened)
    detail = SiteRowDetail(columns=[], cells={})
    queried = 0
    for view in views.get(database_id, []):
        columns = {prop.id: prop for prop in view.columns}
        pending = [
            column
            for column in view.definition.columns
            if column.type != T.TITLE and column.id not in detail.cells
        ]
        if not pending:
            continue
        # Only views that still add properties cost a query, and only so many of them do.
        if queried == ROW_DETAIL_VIEW_LIMIT:
            break
        queried += 1
        group_by, show_groups = _grouping(schemas[database_id], view)
        async with aclosing(
            _view_rows(renderer, databases[database_id], view, group_by, show_groups, row_id)
        ) as rows:
            async for row, _ in rows:
                for column in pending:
                    detail.cells[column.id] = await renderer.cell(row, columns[column.id], columns)
                    detail.columns.append(column)
    return detail if detail.columns else None


async def search_text(renderer: Cells, database_id: uuid.UUID) -> AsyncIterator[str]:
    databases, schemas, views = await _definitions(renderer.session, renderer.opened, {database_id})
    if database_id not in databases:
        return
    for view in views[database_id]:
        for column in view.definition.columns:
            yield column.name
        group_by, show_groups = _grouping(schemas[database_id], view)
        columns = {prop.id: prop for prop in view.columns}
        async with aclosing(
            _view_rows(renderer, databases[database_id], view, group_by, show_groups)
        ) as rows:
            async for row, _ in rows:
                for prop in view.columns:
                    for cell in await renderer.cell(row, prop, columns):
                        if cell.text:
                            yield cell.text


def _grouping(schema: Schema, view: View) -> tuple[Property | None, bool]:
    group_by = schema.get(view.config.get("group_by") or "")
    if group_by is None or group_by.type not in OPTION_TYPES:
        return None, False
    return group_by, group_by in view.columns


async def _view_rows(
    renderer: Cells,
    database: Database,
    view: View,
    group_by: Property | None,
    show_groups: bool,
    row_id: uuid.UUID | None = None,
) -> AsyncIterator[tuple[RowData, list]]:
    config = view.config
    safe = {prop.id for prop in view.columns if prop.type in _FILTERS}
    filters = config.get("filter")
    sorts = [sort for sort in config.get("sorts", []) if sort.get("property") in safe]
    leaves = query._leaves(filters)
    if not view.columns or any(
        leaf.get("property") not in safe or leaf.get("needs_repair") for leaf in leaves
    ):
        # An unsupported filter can only narrow a view.
        return
    hidden = config.get("hidden_groups", [])
    if hidden and group_by is None:
        return
    plan = await query.plan_for_reader(
        renderer.session,
        renderer.reader,
        database,
        query.QuerySpec(
            filter=query.usable_filter(filters, Schema(database.properties)),
            sorts=sorts,
            use_view_group=False,
        ),
    )
    statement = plan.ordered() if row_id is None else plan.matching.where(Page.id == row_id)
    records = await renderer.session.stream(statement, execution_options={"yield_per": 1})
    try:
        async for record in records:
            row = row_from(record)
            key = fitting_value(row, group_by) if group_by else None
            keys = key if isinstance(key, list) and key else [key or None]
            visible_keys = [key for key in keys if key not in hidden]
            if visible_keys:
                yield row, visible_keys if show_groups else [None]
    finally:
        await records.close()


async def _view(renderer: Cells, database: Database, schema: Schema, view: View) -> SiteView:
    config = view.config
    group_by, show_groups = _grouping(schema, view)
    columns = {prop.id: prop for prop in view.columns}
    groups: dict[Any, list[SiteRow]] = defaultdict(list)
    async with aclosing(_view_rows(renderer, database, view, group_by, show_groups)) as rows:
        async for row, keys in rows:
            cells = {prop.id: await renderer.cell(row, prop, columns) for prop in view.columns}
            rendered = SiteRow(id=row.id, cells=cells)
            for key in keys:
                groups[key].append(rendered)
    ordered = dict.fromkeys(
        [*config.get("group_order", []), *(opt["id"] for opt in group_by.options), *groups]
        if group_by and show_groups
        else groups
    )
    return SiteView(
        **view.definition.model_dump(),
        card_size=config.get("card_size", "medium"),
        groups=[
            SiteGroup(
                name=_option(group_by, key) if group_by and key is not None else None,
                rows=groups[key],
            )
            for key in ordered
            if not show_groups or key not in config.get("hidden_groups", [])
        ],
    )
