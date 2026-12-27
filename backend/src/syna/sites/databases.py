"""Read-only database projections. Saved views only see confirmed rows and public cells."""

import uuid
from collections import OrderedDict, defaultdict
from collections.abc import AsyncIterator, Collection, Iterable, Mapping
from contextlib import aclosing
from dataclasses import dataclass
from enum import Enum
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
)
from syna.databases.formula import FormulaError, Value, format_value
from syna.databases.invited import INVITED, invited_among
from syna.databases.models import Database, DatabaseView
from syna.databases.properties import (
    OPTION_TYPES,
    TITLE_ID,
    Property,
    Schema,
    default_schema,
    mention_key,
)
from syna.databases.properties import PropertyType as T
from syna.pages.models import Page
from syna.sharing import content
from syna.sites import render
from syna.sites.schemas import (
    SiteCell,
    SiteColumn,
    SiteGroup,
    SiteNode,
    SitePreviewDatabase,
    SiteRow,
    SiteRowDetail,
    SiteView,
    SiteViewDefinition,
)
from syna.sites.scope import OpenSite

LAYOUTS = ("table", "board", "list")
_SCALARS = frozenset({T.TITLE, T.TEXT, T.NUMBER, T.CHECKBOX, T.DATE, T.PHONE, T.PLACE})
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


class _Filtered(Enum):
    OUT = "out"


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
    if function == "show_unique":
        items = aggregate(function, [value])
        assert isinstance(items, list)
        limit = ROLLUP_SEARCH_VALUES if for_search else ROLLUP_DISPLAY_VALUES + 1
        return [
            (
                sha256(item.encode()).digest() if isinstance(item, str) else item,
                format_value(item)[:ROLLUP_SEARCH_LENGTH] if for_search else _short_display(item),
            )
            for item in items[:limit]
        ]
    if function in ("count_empty", "count_not_empty", "percent_empty", "percent_not_empty"):
        return None if query.is_empty(value) else True
    if function in (
        "percent_checked",
        "percent_unchecked",
        "count_checked",
        "count_unchecked",
        "median",
        "range",
        "date_range",
    ):
        return value
    return aggregate(function, [value])


@dataclass(frozen=True, slots=True)
class Scope:
    """What a projection may show: the pages a site or a public link serves, and its level."""

    project_id: uuid.UUID
    level_rank: int
    # Every page and whiteboard served, with its kind; nothing else is ever named or linked.
    nodes: Mapping[uuid.UUID, SiteNode]
    # The site whose addresses a URL value may point at; None for a public link.
    slug: str | None
    # The views and columns confirmed per database; None shows every saved one.
    confirmed_views: dict[str, dict[str, list[str]]] | None
    # A signed-in person the database was shared with (``syna.grants``): the rows a row rule
    # gives them are theirs. None for the public.
    rows_of: uuid.UUID | None = None
    # Whether the reader sees the names of the people of the workspace anyway.
    names_people: bool = False


def site_scope(opened: OpenSite) -> Scope:
    site = opened.site
    return Scope(
        project_id=site.project_id,
        level_rank=site.level_rank,
        nodes=opened.nodes,
        slug=site.slug,
        confirmed_views=site.confirmed["views"] if site.published_at is not None else None,
    )


class Cells:
    def __init__(self, session: AsyncSession, scope: Scope, *, for_search: bool = False) -> None:
        self.session = session
        self.scope = scope
        self.for_search = for_search
        self.reader = Reader(
            project_id=scope.project_id,
            level_rank=scope.level_rank,
            published_pages=scope.nodes.keys(),
            rows_of=scope.rows_of,
        )
        self.names: dict[uuid.UUID, str] = {}
        self.eligible: dict[uuid.UUID, _Target | None] = {}
        self.computer = Computer(session, self.reader)
        # One compact contribution per rollup property and target row.
        self.rollup_cache: OrderedDict[tuple[uuid.UUID, str, uuid.UUID], Value | _Filtered] = (
            OrderedDict()
        )

    def targets(
        self, row: RowData, relation: Property
    ) -> tuple[uuid.UUID | None, list[uuid.UUID], bool]:
        target_db = _uuid(relation.config.get("database_id"))
        database = self.scope.nodes.get(target_db)
        if database is None or database.kind != "database":
            return None, [], True
        raw = fitting_value(row, relation) or []
        targets = [_uuid(value) for value in raw]
        shown = [
            target
            for target in targets
            if (node := self.scope.nodes.get(target))
            and node.kind == "row"
            and node.parent_id == target_db
        ]
        return target_db, shown, len(shown) != len(targets)

    async def rollup(self, row: RowData, prop: Property, columns: dict[str, Property]) -> SiteCell:
        try:
            self.computer.charge(1)
            return await self._rollup(row, prop, columns)
        except FormulaError:
            return SiteCell(placeholder=True)

    async def _target(self, database_id: uuid.UUID) -> "_Target | None":
        if database_id not in self.eligible:
            databases, schemas, views = await _definitions(self.session, self.scope, {database_id})
            listed = views.get(database_id, [])
            column_sets = [{prop.id for prop in view.columns} for view in listed]
            self.eligible[database_id] = (
                _Target(
                    databases[database_id],
                    schemas[database_id],
                    set.intersection(*column_sets) if column_sets else set(),
                    listed,
                )
                if database_id in databases
                else None
            )
        return self.eligible[database_id]

    async def _rollup(self, row: RowData, prop: Property, columns: dict[str, Property]) -> SiteCell:
        hidden = SiteCell(placeholder=True)
        relation = columns.get(prop.config.get("relation_property_id") or "")
        if relation is None or relation.type != T.RELATION:
            return hidden
        target_db, targets, restricted = self.targets(row, relation)
        self.computer.charge(len(targets))
        if restricted or target_db is None:
            return hidden
        found = await self._target(target_db)
        if found is None:
            return hidden
        target = found.schema.get(prop.config.get("target_property_id") or "")
        if target is None or target.id not in found.eligible or target.type not in _FILTERS:
            return hidden
        function = prop.config.get("function", "count")
        tree = prop.config.get("filter")
        for leaf in query._leaves(tree):
            column = found.schema.get(leaf["property"])
            if (
                column is None
                or column.id not in found.eligible
                or column.type not in _FILTERS
                or not query.rollup_condition_fits(column, leaf)
            ):
                return hidden
        if function == "count" and tree is None:
            # The confirmed tree already checked every target's parent, kind and access.
            return SiteCell(text=format_value(float(len(targets))))
        values = await self._target_values(
            row.database_id, prop.id, function, target_db, target, targets, tree
        )
        if values is None:
            return hidden
        self.computer.charge(sum(len(value) for value in values if isinstance(value, list)))
        if function in ("show_original", "show_unique"):
            items = (item for part in values if isinstance(part, list) for item in part)
            if function == "show_unique":
                items = (display for _, display in dict.fromkeys(items))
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
        tree: dict | None,
    ) -> list[Value] | None:
        ids = set(targets)
        cache = self.rollup_cache
        values = {
            key: cache[source, rollup_id, key] for key in ids if (source, rollup_id, key) in cache
        }
        missing = ids - values.keys()
        if prop.type == T.TITLE and tree is None:
            # Titles are public: every target is a page of the scope.
            for key in missing:
                values[key] = _rollup_partial(
                    function, self.scope.nodes[key].title, for_search=self.for_search
                )
        elif missing:
            await self._exposed_values(database, prop, function, missing, values, tree)
        if len(values) != len(ids):
            return None
        for key in targets:
            cache_key = (source, rollup_id, key)
            cache[cache_key] = values[key]
            cache.move_to_end(cache_key)
            if len(cache) > ROLLUP_CACHE_SIZE:
                cache.popitem(last=False)
        return [value for key in targets if (value := values[key]) is not _Filtered.OUT]

    async def _exposed_values(
        self,
        database_id: uuid.UUID,
        prop: Property,
        function: str,
        missing: set[uuid.UUID],
        values: dict[uuid.UUID, Value | _Filtered],
        tree: dict | None,
    ) -> None:
        """The values of ``prop`` for the rows a view of their database shows it for.

        The same rule as a row's own page (:func:`row_detail`): a row a view filters out,
        or keeps in a hidden group, does not show that view's properties.
        """
        found = await self._target(database_id)
        if found is None:
            return
        queried = 0
        for view in found.views:
            if not missing or queried == ROW_DETAIL_VIEW_LIMIT:
                break
            if prop not in view.columns:
                continue
            queried += 1
            group_by, show_groups = _grouping(found.schema, view)
            async with aclosing(
                _view_rows(self, found.database, view, group_by, show_groups, missing)
            ) as rows:
                async for row, _ in rows:
                    if tree is not None and not await self.computer.passes_filter(
                        row, found.schema, tree
                    ):
                        values[row.id] = _Filtered.OUT
                        continue
                    value = await self.computer._stored_value(
                        row, prop, date_range=function == "date_range"
                    )
                    items = len(value) if isinstance(value, list) else 1
                    self.computer.charge(items + output_size(value) // 64)
                    values[row.id] = _rollup_partial(function, value, for_search=self.for_search)
            missing = missing - values.keys()

    async def cell(
        self, row: RowData, prop: Property, columns: dict[str, Property]
    ) -> list[SiteCell]:
        kind = prop.type
        if kind == T.TITLE:
            return [SiteCell(text=row.title, target=row.id)]
        if kind == T.RELATION:
            _, targets, restricted = self.targets(row, prop)
            cells = [
                SiteCell(text=self.scope.nodes[target].title, target=target) for target in targets
            ]
            return [*cells, SiteCell(placeholder=True)] if restricted else cells
        if kind == T.ROLLUP:
            return [await self.rollup(row, prop, columns)]
        value = fitting_value(row, prop)
        if kind == T.PAGE:
            targets = [_uuid(item) for item in value or []]
            shown = [
                target
                for target in targets
                if (node := self.scope.nodes.get(target)) and node.kind == "doc"
            ]
            cells = [
                SiteCell(text=self.scope.nodes[target].title, target=target) for target in shown
            ]
            return [*cells, SiteCell(placeholder=True)] if len(shown) != len(targets) else cells
        if kind == T.MENTION:
            # Only what the site publishes, and days: a person is for the workspace to know.
            cells = []
            for item in value or []:
                if mention_key(item) == item and len(item) == 10:
                    cells.append(SiteCell(text=item))
                elif node := self.scope.nodes.get(_uuid(item)):
                    cells.append(SiteCell(text=node.title, target=node.id))
            hidden = len(cells) != len(value or [])
            return [*cells, SiteCell(placeholder=True)] if hidden else cells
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
            target = render.url_target(value, self.scope.slug, self.scope.nodes.keys())
            return (
                [SiteCell(text=self.scope.nodes[target].title, target=target)]
                if target
                else [SiteCell(placeholder=True)]
            )
        if kind == T.SUB_PAGES:
            return [
                SiteCell(text=node.title, target=node.id)
                for node in self.scope.nodes.values()
                if node.parent_id == row.id
            ]
        if kind in _SCALARS or (kind == T.EMAIL and self.scope.rows_of is not None):
            return [SiteCell(text=_text(value))]
        if kind == T.PERSON and self.scope.names_people:
            people = [_uuid(item) for item in value or []]
            unknown = {person for person in people if person} - self.names.keys()
            self.names |= dict.fromkeys(unknown, "") | await content.user_names(
                self.session, unknown
            )
            missing = {person for person in unknown if not self.names[person]}
            self.names |= dict.fromkeys(await invited_among(self.session, missing), INVITED)
            return [
                SiteCell(text=name)
                if (name := self.names.get(person))
                else SiteCell(placeholder=True)
                for person in people
            ]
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


@dataclass(slots=True)
class _Target:
    """A database rollups read from: its schema, the properties every view shows, its views."""

    database: Database
    schema: Schema
    eligible: set[str]
    views: list[View]


def _named(prop: Property, scope: Scope) -> bool:
    """Whether a column may show its name: a relation to a database outside the scope may be
    named after that database (the other side of a two-way relation is, by default)."""
    if prop.type != T.RELATION:
        return True
    node = scope.nodes.get(_uuid(prop.config.get("database_id")))
    return node is not None and node.kind == "database"


def _narrows(config: dict[str, Any]) -> bool:
    return bool(config.get("filter") or config.get("hidden_groups"))


async def _definitions(
    session: AsyncSession,
    scope: Scope,
    database_ids: set[uuid.UUID] | None = None,
) -> tuple[dict[uuid.UUID, Database], dict[uuid.UUID, Schema], dict[uuid.UUID, list[View]]]:
    ids = {
        key
        for key in (scope.nodes if database_ids is None else database_ids)
        if (node := scope.nodes.get(key)) and node.kind == "database"
    }
    if not ids:
        return {}, {}, {}
    records = await session.scalars(select(Database).where(Database.id.in_(ids)))
    databases = {database.id: database for database in records}
    for key in ids - databases.keys():
        # A database page without a stored schema has the default one (see syna.databases.access).
        databases[key] = Database(
            id=key, description="", properties=default_schema(), next_number=1, schema_version=0
        )
    schemas = {key: Schema(database.properties) for key, database in databases.items()}
    saved: dict[uuid.UUID, list[DatabaseView]] = defaultdict(list)
    # Its own views of a layout shown as the default table, as far as they narrow it.
    replaced: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    found = (
        await session.scalars(
            select(DatabaseView)
            .where(
                DatabaseView.database_id.in_(ids),
                DatabaseView.deleted_at.is_(None),
                # The view of a block, only from a page that is served.
                DatabaseView.page_id.is_(None) | DatabaseView.page_id.in_(list(scope.nodes)),
            )
            # The database's own views first: the first of them is the one a database opens on.
            .order_by(
                DatabaseView.page_id.is_not(None),
                DatabaseView.position,
                DatabaseView.created_at,
                DatabaseView.id,
            )
        )
    ).all()
    # ...and only while a block of that page shows it, as the page is served.
    owners = {view.page_id for view in found if view.page_id is not None}
    shown = {
        (owner, database_id, view_id)
        for owner, snapshot in (
            await session.execute(
                select(Page.id, Page.content_json).where(
                    Page.id.in_(owners), Page.has_inserted_answer.is_(False)
                )
            )
            if owners
            else ()
        )
        for database_id, view_id in content.public_database_blocks(
            snapshot, site=scope.slug is not None
        )
    }
    for view in found:
        if view.page_id is not None and (view.page_id, view.database_id, view.id) not in shown:
            continue
        if view.layout in LAYOUTS:
            saved[view.database_id].append(view)
        elif view.page_id is None:
            narrowing = ("filter", "group_by", "hidden_groups")
            replaced[view.database_id].append(
                {name: view.active_config[name] for name in narrowing if name in view.active_config}
            )
    confirmed = scope.confirmed_views
    views: dict[uuid.UUID, list[View]] = {}
    for key, schema in schemas.items():
        views[key] = []
        allowed = confirmed.get(str(key), {}) if confirmed is not None else None
        listed: list[DatabaseView | None] = list(saved[key])
        if all(view.page_id is not None for view in saved[key]):
            # A database without views of its own shows its default table.
            listed.insert(0, None)
        for view in listed:
            view_key = str(view.id) if view else "default"
            if allowed is not None and view_key not in allowed:
                continue
            if view:
                config = view.active_config
            else:
                # The rows of the widest of the views it stands for, never those they leave out.
                config = {"visible_properties": ["title"]} | next(
                    (own for own in replaced[key] if not _narrows(own)),
                    replaced[key][0] if replaced[key] else {},
                )
            layout = view.layout if view else "table"
            props = _columns(schema, config)
            row_open = config.get("row_open")
            if allowed is not None:
                props = [prop for prop in props if prop.id in allowed[view_key]]
            elif (
                scope.slug is None
                and (title := schema.get(TITLE_ID)) is not None
                and title not in props
            ):
                # On a public link the title is structural: boards and lists keep it out of
                # their card properties, yet they list their rows. A site preview does not
                # add it, so a site confirms only the columns its views show.
                props.insert(0, title)
            definition = SiteViewDefinition(
                id=view.id if view else None,
                name=view.name if view else None,
                page_id=view.page_id if view else None,
                layout=layout,
                row_open=row_open if row_open in ("side", "full") else "center",
                columns=[
                    SiteColumn(
                        id=prop.id,
                        name=prop.name if _named(prop, scope) else "",
                        name_hidden=not _named(prop, scope),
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


async def preview_views(session: AsyncSession, scope: Scope) -> list[SitePreviewDatabase]:
    _, _, definitions = await _definitions(session, scope)
    return [
        SitePreviewDatabase(
            id=key,
            title=node.title,
            views=[view.definition for view in definitions[key]],
        )
        for key, node in scope.nodes.items()
        if key in definitions
    ]


async def views_for(
    session: AsyncSession, scope: Scope, database_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[SiteView]]:
    databases, schemas, views = await _definitions(session, scope, database_ids)
    renderer = Cells(session, scope)
    return {
        key: [await _view(renderer, databases[key], schemas[key], view) for view in views[key]]
        for key in database_ids & databases.keys()
    }


async def one_view(
    session: AsyncSession, scope: Scope, database_id: uuid.UUID, view_id: uuid.UUID | None
) -> tuple[list[SiteViewDefinition], SiteView | None]:
    """The views of a database, and one of them with its rows: ``view_id``, or the first.

    None for the rows when the database or the view is not in the scope.
    """
    databases, schemas, views = await _definitions(session, scope, {database_id})
    # The view of a block is listed only when it is the one asked for.
    listed = [
        view
        for view in views.get(database_id, [])
        if view.definition.page_id is None or view.definition.id == view_id
    ]
    chosen = next(
        (view for view in listed if view_id is None or view.definition.id == view_id), None
    )
    if chosen is None:
        return [view.definition for view in listed], None
    renderer = Cells(session, scope)
    shown = await _view(renderer, databases[database_id], schemas[database_id], chosen)
    return [view.definition for view in listed], shown


async def row_detail(
    session: AsyncSession, scope: Scope, row_id: uuid.UUID, database_id: uuid.UUID
) -> SiteRowDetail | None:
    databases, schemas, views = await _definitions(session, scope, {database_id})
    renderer = Cells(session, scope)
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
            _view_rows(renderer, databases[database_id], view, group_by, show_groups, {row_id})
        ) as rows:
            async for row, _ in rows:
                for column in pending:
                    detail.cells[column.id] = await renderer.cell(row, columns[column.id], columns)
                    detail.columns.append(column)
    return detail if detail.columns else None


async def unseen(session: AsyncSession, scope: Scope) -> set[uuid.UUID]:
    """The rows no view of their database shows, and the pages inside them.

    A row is a page like the others, but who publishes a database is shown its views: what
    all of them filter out, or keep in a hidden group, is not named, listed or opened."""
    rows: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for node in scope.nodes.values():
        parent = scope.nodes.get(node.parent_id) if node.kind == "row" else None
        if parent is not None and parent.kind == "database":
            rows[parent.id].add(node.id)
    if not rows:
        return set()
    databases, schemas, views = await _definitions(session, scope, set(rows))
    renderer = Cells(session, scope)
    hidden: set[uuid.UUID] = set()
    for key, left in rows.items():
        if any(view.columns and not _narrows(view.config) for view in views[key]):
            continue
        for view in views[key]:
            if not left:
                break
            grouping = _grouping(schemas[key], view)
            async with aclosing(
                _view_rows(renderer, databases[key], view, *grouping, frozenset(left))
            ) as shown:
                async for row, _ in shown:
                    left.discard(row.id)
        hidden |= left
    if hidden:
        inside: dict[uuid.UUID | None, list[uuid.UUID]] = defaultdict(list)
        for node in scope.nodes.values():
            inside[node.parent_id].append(node.id)
        pending = list(hidden)
        while pending:
            for child in inside[pending.pop()]:
                if child not in hidden:
                    hidden.add(child)
                    pending.append(child)
    return hidden


async def search_text(renderer: Cells, database_id: uuid.UUID) -> AsyncIterator[str]:
    databases, schemas, views = await _definitions(renderer.session, renderer.scope, {database_id})
    if database_id not in databases:
        return
    for view in views[database_id]:
        for column in view.definition.columns:
            if column.name:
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
    row_ids: Collection[uuid.UUID] | None = None,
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
    statement = (
        plan.ordered() if row_ids is None else plan.matching.where(Page.id.in_(list(row_ids)))
    )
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
