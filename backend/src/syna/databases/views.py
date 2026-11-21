"""Saved views of a database: layout, visible properties, filters, sorts and groups.

The configuration of a view is one JSON object; every key has a default, and
an update replaces only the keys it names:

* ``visible_properties``: property ids in display order, or null for all.
* ``property_widths``: ``{property id: width in pixels}`` (40 to 2000).
* ``filter``: a filter tree (see ``syna.databases.query.clean_filter``) or null.
  Conditions marked ``needs_repair`` after a conversion are kept for editing.
* ``sorts``: ``[{"property": id, "direction": "ascending" | "descending"}]``.
* ``group_by``: a select, multi-select, status or person property, or null;
  boards are grouped by it.
* ``group_order``: group keys (option ids, user ids, null for "no value") in
  display order, the board column order; ``hidden_groups``: keys not shown;
  ``hide_empty_groups``: leave out groups without rows.
* ``date_property``: the date shown by calendars and timelines.
* ``cover``: what a gallery card shows: ``"body"``, a files property, or null.
* ``card_size``: ``small``, ``medium`` or ``large``; ``wrap_cells``: a boolean.
* ``chart``: the chart type, axis, split, aggregation and appearance.
* ``calculations``: ``{property id: function}``, shown under the columns (see
  ``syna.databases.calculations``); an update replaces the whole map, and
  ``"none"`` leaves a property out.

A view that refers to a property deleted since keeps the reference: the query
ignores it, and it works again if the property is restored.
"""

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.databases import calculations, query
from syna.databases.access import DatabaseAccess, conflict, load_database, not_found
from syna.databases.charts import clean_chart
from syna.databases.models import DatabaseView, DatabaseViewLayout
from syna.databases.properties import (
    OPTION_TYPES,
    Property,
    PropertyType,
    Schema,
    invalid,
    is_empty,
)
from syna.errors import ApiError
from syna.workspaces.models import Role

T = PropertyType
_DEFAULTS: dict[str, Any] = {
    "visible_properties": None,
    "property_widths": {},
    "filter": None,
    "sorts": [],
    "group_by": None,
    "group_order": [],
    "hidden_groups": [],
    "hide_empty_groups": False,
    "date_property": None,
    "cover": None,
    "card_size": "medium",
    "wrap_cells": False,
    "calculations": {},
    "chart": None,
}
_DATE_TYPES = frozenset({T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
_TEXT_TYPES = frozenset({T.TEXT, T.URL, T.EMAIL, T.PHONE})
_EQUALITY = {"equals": "contains", "does_not_equal": "does_not_contain"}


def default_config() -> dict[str, Any]:
    return {
        key: (value.copy() if isinstance(value, dict | list) else value)
        for key, value in _DEFAULTS.items()
    }


def _property(schema: Schema, value: Any, kinds: frozenset[PropertyType], what: str) -> str | None:
    if value is None:
        return None
    prop = schema.get(str(value))
    if prop is None or prop.type not in kinds:
        raise invalid(f"{what} must be a property of type {', '.join(sorted(kinds))}")
    return prop.id


def _keys(value: Any, what: str) -> list[str | None]:
    if not isinstance(value, list) or len(value) > 500:
        raise invalid(f"{what} is a list of group keys")
    if not all(item is None or (isinstance(item, str) and len(item) <= 64) for item in value):
        raise invalid(f"{what} is a list of group keys")
    return list(dict.fromkeys(value))


def clean_config(
    config: Mapping[str, Any], schema: Schema, previous: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The full configuration of a view: ``previous`` with the keys of ``config`` replaced."""

    result = {**default_config(), **(previous or {})}
    for key, value in config.items():
        if key not in _DEFAULTS:
            raise invalid(f"Unknown view option {key!r}")
        if key == "visible_properties":
            if value is not None:
                if not isinstance(value, list) or any(schema.get(str(v)) is None for v in value):
                    raise invalid("visible_properties lists properties of this database")
                value = list(dict.fromkeys(str(v) for v in value))
        elif key == "property_widths":
            if not isinstance(value, Mapping) or not all(
                schema.get(str(k)) is not None
                and isinstance(v, int)
                and not isinstance(v, bool)
                and 40 <= v <= 2000
                for k, v in value.items()
            ):
                raise invalid("property_widths maps properties to a width from 40 to 2000")
            value = {str(k): v for k, v in value.items()}
        elif key == "filter":
            value = query.clean_filter(value, schema, previous=result["filter"]) if value else None
        elif key == "sorts":
            value = query.clean_sorts(value, schema)
        elif key == "group_by":
            value = _property(schema, value, query.GROUPABLE, "group_by")
        elif key in ("group_order", "hidden_groups"):
            value = _keys(value, key)
        elif key == "date_property":
            value = _property(schema, value, _DATE_TYPES, "date_property")
        elif key == "cover":
            if value != "body":
                value = _property(schema, value, frozenset({T.FILES}), "cover")
        elif key == "chart":
            value = clean_chart(value, schema) if value is not None else None
        elif key == "calculations":
            value = calculations.clean_calculations(value, schema)
        elif key == "card_size":
            if value not in ("small", "medium", "large"):
                raise invalid("card_size is small, medium or large")
        elif not isinstance(value, bool):
            raise invalid(f"{key} is true or false")
        result[key] = value
    return result


def _person_condition(
    old: Property,
    operator: str,
    value: Any,
    transform: Callable[[Any], tuple[Any, bool, bool]],
) -> tuple[str, Any] | None:
    def people(option: str) -> tuple[list[str], bool]:
        source = [option] if old.type is T.MULTI_SELECT else option
        target, lost, _ = transform(source)
        return target or [], lost

    if operator in ("is_empty", "is_not_empty"):
        if all(people(option["id"])[0] for option in old.options):
            return operator, value
        return None
    if operator in ("is_any_of", "is_none_of"):
        options = list(dict.fromkeys(value))
        if len(options) != 1:
            return None
        value = options[0]
        operator = "equals" if operator == "is_any_of" else "does_not_equal"
    targets, lost = people(value)
    if lost or len(targets) != 1:
        return None
    person = targets[0]
    # Another option could also make the new condition match the row.
    if any(person in people(option["id"])[0] for option in old.options if option["id"] != value):
        return None
    return _EQUALITY.get(operator, operator), person


def _migrate_filter(
    node: dict[str, Any],
    old: Property,
    new: Property,
    transform: Callable[[Any], tuple[Any, bool, bool]],
) -> dict[str, Any]:
    for join in ("and", "or"):
        if join in node:
            return {join: [_migrate_filter(child, old, new, transform) for child in node[join]]}
    if node["property"] != old.id or node.get("needs_repair"):
        return node

    repair = {**node, "needs_repair": True}
    try:
        original = query.clean_filter(node, Schema([old.dump()]))
    except ApiError:
        return repair
    operator, value = original["operator"], original["value"]
    if old.type in OPTION_TYPES and new.type is T.PERSON:
        condition = _person_condition(old, operator, value, transform)
        if condition is None:
            return repair
        operator, value = condition
    elif operator in ("is_empty", "is_not_empty"):
        pass
    elif old.type in OPTION_TYPES and new.type in OPTION_TYPES:
        if old.type is T.MULTI_SELECT:
            operator = {contains: equals for equals, contains in _EQUALITY.items()}.get(
                operator, operator
            )
        elif new.type is T.MULTI_SELECT:
            operator = _EQUALITY.get(operator, operator)
        many = operator in ("is_any_of", "is_none_of")
        converted = []
        for option in value if many else [value]:
            source = [option] if old.type is T.MULTI_SELECT else option
            target, lost, _ = transform(source)
            if lost or is_empty(target) or (isinstance(target, list) and len(target) != 1):
                return repair
            converted.append(target[0] if isinstance(target, list) else target)
        value = list(dict.fromkeys(converted)) if many else converted[0]
    elif (
        {old.type, new.type} <= _TEXT_TYPES
        or {old.type, new.type} <= _DATE_TYPES
        or {old.type, new.type} <= {T.NUMBER, T.UNIQUE_ID}
    ):
        pass
    elif operator in _EQUALITY and (
        (old.type in _TEXT_TYPES and new.type in (T.NUMBER, T.SELECT, T.STATUS))
        or (old.type in (T.NUMBER, T.SELECT, T.STATUS) and new.type in _TEXT_TYPES)
    ):
        value, lost, _ = transform(value)
        if lost or is_empty(value):
            return repair
    else:
        return repair
    try:
        return query.clean_filter(
            {**node, "operator": operator, "value": value}, Schema([new.dump()])
        )
    except ApiError:
        return repair


async def migrate_property_filters(
    session: AsyncSession,
    database_id: uuid.UUID,
    old: Property,
    new: Property,
    transform: Callable[[Any], tuple[Any, bool, bool]],
    *,
    restore: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Migrate saved conditions under the schema lock, keeping obsolete ones for repair."""
    changes = {}
    statement = (
        select(DatabaseView)
        .where(
            DatabaseView.database_id == database_id,
            DatabaseView.config["filter"].astext.is_not(None),
        )
        .order_by(DatabaseView.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for view in await session.scalars(statement):
        before = view.config["filter"]
        previous = (restore or {}).get(str(view.id))
        after = (
            previous[0]
            if previous is not None and before == previous[1]
            else _migrate_filter(before, old, new, transform)
        )
        if before != after:
            view.config = {**view.config, "filter": after}
            changes[str(view.id)] = [before, after]
    return changes


async def list_views(session: AsyncSession, database_id: uuid.UUID) -> list[DatabaseView]:
    views = await session.scalars(
        select(DatabaseView)
        .where(DatabaseView.database_id == database_id)
        .order_by(DatabaseView.position, DatabaseView.created_at, DatabaseView.id)
    )
    return list(views)


async def get_view(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID
) -> DatabaseView:
    view = await session.get(DatabaseView, view_id, populate_existing=True)
    if view is None or view.database_id != found.id:
        raise not_found("View")
    return view


async def _record(
    session: AsyncSession, found: DatabaseAccess, action: str, view: DatabaseView, *, audit: bool
) -> None:
    await events.emit(
        session,
        action,
        workspace_id=found.page.workspace_id,
        target_type="database_view",
        target_id=view.id,
        metadata={"database_id": found.id, "layout": view.layout},
        payload={"name": view.name},
        audit=audit,
    )


def _name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > 120:
        raise invalid("A view name has 1 to 120 characters")
    return cleaned


async def create_view(
    session: AsyncSession,
    found: DatabaseAccess,
    *,
    name: str,
    layout: DatabaseViewLayout,
    config: Mapping[str, Any] | None = None,
) -> DatabaseView:
    permissions.ensure_role(found.access, Role.EDITOR)
    database = await load_database(session, found.id, for_share=True)
    schema = Schema(database.properties)
    position = await session.scalar(
        select(func.coalesce(func.max(DatabaseView.position), -1) + 1).where(
            DatabaseView.database_id == found.id
        )
    )
    view = DatabaseView(
        database_id=found.id,
        name=_name(name),
        layout=layout,
        position=position or 0,
        config=clean_config(config or {}, schema),
        created_by_id=found.access.user_id,
    )
    session.add(view)
    await session.flush()
    await _record(session, found, "database_view.create", view, audit=True)
    return view


async def update_view(
    session: AsyncSession,
    found: DatabaseAccess,
    view: DatabaseView,
    changes: Mapping[str, Any],
) -> DatabaseView:
    """Rename, change the layout, or replace some keys of the configuration."""
    permissions.ensure_role(found.access, Role.EDITOR)
    config = changes.get("config")
    if config is not None:
        database = await load_database(session, found.id, for_share=True)
        view = await get_view(session, found, view.id)
        view.config = clean_config(config, Schema(database.properties), view.config)
    if changes.get("name") is not None:
        view.name = _name(changes["name"])
    if changes.get("layout") is not None:
        view.layout = DatabaseViewLayout(changes["layout"])
    await session.flush()
    await _record(session, found, "database_view.update", view, audit=False)
    return view


async def move_view(
    session: AsyncSession, found: DatabaseAccess, view: DatabaseView, before_id: uuid.UUID | None
) -> None:
    permissions.ensure_role(found.access, Role.EDITOR)
    others = [other for other in await list_views(session, found.id) if other.id != view.id]
    ids = [other.id for other in others]
    if before_id is not None and before_id not in ids:
        raise not_found("View to place this one before")
    others.insert(ids.index(before_id) if before_id else len(others), view)
    for position, other in enumerate(others):
        other.position = position
    await session.flush()


async def delete_view(session: AsyncSession, found: DatabaseAccess, view: DatabaseView) -> None:
    permissions.ensure_role(found.access, Role.EDITOR)
    count = await session.scalar(select(func.count()).where(DatabaseView.database_id == found.id))
    if (count or 0) <= 1:
        raise conflict("A database keeps at least one view")
    await _record(session, found, "database_view.delete", view, audit=True)
    await session.delete(view)
    await session.flush()
