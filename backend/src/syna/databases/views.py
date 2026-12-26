"""Saved views of a database: layout, visible properties, filters, sorts and groups.

The configuration of a view is one JSON object; every key has a default, and
an update replaces only the keys it names:

* ``visible_properties``: property ids in display order, or null for all.
* ``property_widths``: ``{property id: width in pixels}`` (40 to 2000).
* ``filter``: a filter tree (see ``syna.databases.query.clean_filter``) or null.
  Conditions marked ``needs_repair`` after a conversion suspend the filter.
* ``sorts``: ``[{"property": id, "direction": "ascending" | "descending"}]``.
* ``group_by``: a select, multi-select, status, person, relation, checkbox, number, text or
  date property, or null; boards are grouped by it. ``group_dates_by``: ``day``, ``week``,
  ``month`` or ``year``, how dates are grouped.
* ``group_order``: group keys (option, user or related row ids, null for "no value") in
  display order, the board column order; ``hidden_groups``: keys not shown;
  ``hide_empty_groups``: leave out named groups without rows;
  ``show_empty_no_value``: include the empty group without a value.
* ``date_property``: the date shown by calendars and timelines.
* ``place_property``: the place that puts each row on a map.
* ``cover``: what a gallery card shows: ``"page_cover"`` (the cover of the row's page),
  ``"body"``, a files property, or null.
* ``card_size``: ``small``, ``medium`` or ``large``; ``wrap_cells``: a boolean.
* ``row_limit``: rows shown at a time in tables and lists (10, 25, 50 or 100), or null for all.
* ``chart``: the chart type, axis, split, aggregation and appearance.
* ``default_template``: the id of the row template New starts from in this view, or null for
  an empty row. A template deleted since counts as none.
* ``locked``: a boolean. The layout and configuration of a locked view stay as they are
  until it is unlocked; its rows, name and place among the views can still change.
* ``property_wrap_limits``: ``{property id: 1, 2, 3 or "all"}``. An omitted
  property inherits ``wrap_cells``.
* ``subgroup_by``: a second property to group by: the lanes of a board.
* ``nest_by``: a two-way relation of the database to itself that holds the parent of each row:
  a table shows sub-items under their parent.
* ``frozen``: a table keeps its columns up to this property in sight while it scrolls
  sideways; null freezes the title only.
* ``colors``: ``[{"property", "operator", "value", "color", "target"}]``: rows that meet the
  condition take the color, whole (``target`` null) or in the cell of one property. The first
  that matches wins (see ``syna.databases.query.clean_colors``).
* ``calculations``: ``{property id: function}``, shown under the columns (see
  ``syna.databases.calculations``); an update replaces the whole map, and
  ``"none"`` leaves a property out.

Options that refer to a deleted property are detached until it is restored.

A view can belong to a page instead (``page_id``): the view of a database block in that
page (``syna.pages.document``, "Embedded databases"). It is a view like the others, kept
in step with the schema the same way, but it is not among the database's own views: the
editors of the page change it, it leaves with the block (in the trash of views, brought
back when the block comes back) and goes for good with the page. Copying the page copies
it.
"""

import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, events, permissions
from syna.databases import calculations, query
from syna.databases.access import (
    DatabaseAccess,
    Reader,
    conflict,
    get_database,
    load_database,
    not_found,
    recheck_schema_edit,
)
from syna.databases.charts import clean_chart
from syna.databases.compute import Computer, RowData, _uuids
from syna.databases.models import (
    DETACHED_VIEW_OPTIONS,
    Database,
    DatabaseForm,
    DatabaseView,
    DatabaseViewLayout,
)
from syna.databases.properties import Property, PropertyType, Schema, invalid
from syna.errors import ApiError
from syna.pages import document
from syna.pages import service as pages
from syna.pages.models import Page
from syna.workspaces.models import Role

T = PropertyType
_DEFAULTS: dict[str, Any] = {
    "visible_properties": None,
    "property_widths": {},
    "property_wrap_limits": {},
    "filter": None,
    "sorts": [],
    "group_by": None,
    "group_dates_by": "month",
    "group_order": [],
    "hidden_groups": [],
    "hide_empty_groups": False,
    "show_empty_no_value": False,
    "date_property": None,
    "place_property": None,
    "cover": None,
    "card_size": "medium",
    "wrap_cells": False,
    "subgroup_by": None,
    "nest_by": None,
    "frozen": None,
    "colors": [],
    "row_limit": 25,
    "row_open": "center",
    "calculations": {},
    "chart": None,
    "default_template": None,
    "locked": False,
}
_DATE_TYPES = frozenset({T.DATE, T.CREATED_TIME, T.LAST_EDITED_TIME})
# What a gallery card can show besides the images of a files property.
COVER_SOURCES = frozenset({"body", "page_cover"})
_GROUP_KEY_OPTIONS = ("group_order", "hidden_groups")
# What update_view changes in the configuration besides ``config`` itself.
_SETTING_CHANGES = (
    "move_visible_property",
    "set_property_wrap_limit",
    "set_property_width",
    "set_property_visibility",
)
# A new view of a page waits this long for its block to be stored with the page.
_UNSHOWN_GRACE = timedelta(minutes=10)
# Saved conditions awaiting repair after a conversion still count toward the limits.
_QUERY_OPTIONS: dict[str, Callable[..., Any]] = {
    "filter": lambda node, schema, **kwargs: query.clean_filter(
        node, schema, previous=node, **kwargs
    ),
    "sorts": query.clean_sorts,
}


def default_config() -> dict[str, Any]:
    return {
        key: (value.copy() if isinstance(value, dict | list) else value)
        for key, value in _DEFAULTS.items()
    }


def _prune_filter(node: dict[str, Any], missing: Callable[[str], bool]) -> dict[str, Any] | None:
    for key in ("and", "or"):
        if key in node:
            children = [kept for child in node[key] if (kept := _prune_filter(child, missing))]
            return {key: children} if children or not node[key] else None
    return None if missing(node["property"]) else node


def _merge_filter(
    original: dict[str, Any], edited: dict[str, Any] | None, detached: set[str]
) -> dict[str, Any] | None:
    """Put detached branches back beside their surviving siblings at each edited group."""
    active = _prune_filter(original, detached.__contains__)
    if active == original:
        return edited
    if edited is None:
        return _prune_filter(original, lambda prop: prop not in detached)
    if active == edited:
        return original

    old_join = next((key for key in ("and", "or") if key in original), None)
    new_join = next((key for key in ("and", "or") if key in edited), None)
    if active is None:
        # Preserve a wholly detached subtree with its original join.
        if new_join:
            hidden = original[old_join] if old_join == new_join else [original]
            return {new_join: [*hidden, *edited[new_join]]}
        return {"and": [original, edited]}
    # A single replacement condition can occupy the surviving slot of an old group.
    assert old_join is not None
    children = original[old_join]
    replacements = list(edited[new_join]) if new_join else [edited]
    projected = [_prune_filter(child, detached.__contains__) for child in children]
    matched: dict[int, int] = {}
    available = list(range(len(replacements)))
    # Match unchanged siblings first, then edited leaves by property and groups by position.
    for exact in (True, False):
        for index, child in enumerate(projected):
            if child is None or index in matched:
                continue
            for slot in available:
                candidate = replacements[slot]
                same = (
                    child == candidate
                    if exact
                    else child.get("property") == candidate.get("property")
                )
                if same:
                    matched[index] = slot
                    available.remove(slot)
                    break
    # Unmatched hidden children precede the next matched sibling, or follow the last one.
    before: list[list[dict[str, Any]]] = [[] for _ in range(len(replacements) + 1)]
    anchor = len(replacements)
    for index in reversed(range(len(children))):
        if index in matched:
            anchor = matched[index]
            replacements[anchor] = _merge_filter(children[index], replacements[anchor], detached)
        elif hidden := _merge_filter(children[index], None, detached):
            before[anchor].append(hidden)
    result = []
    for slot, child in enumerate(replacements):
        result.extend(reversed(before[slot]))
        result.append(child)
    result.extend(reversed(before[-1]))
    return {new_join or old_join: result}


def _merge_sorts(
    original: list[dict[str, str]], edited: list[dict[str, str]], detached: set[str]
) -> list[dict[str, str]]:
    # A detached sort stays before its next surviving neighbour, or at the end.
    result = list(edited)
    anchor = len(result)
    for sort in reversed(original):
        prop = sort["property"]
        if prop in detached:
            result.insert(anchor, sort)
        else:
            anchor = next(
                (i for i, entry in enumerate(result) if entry["property"] == prop), anchor
            )
    return result


def _prune_config(config: dict[str, Any], missing: Callable[[str], bool]) -> dict[str, Any]:
    """Remove references to selected properties while keeping the other options and their order."""
    clean = config.copy()
    for key in ("group_by", "date_property", "place_property", "cover"):
        if (
            (property_id := config.get(key))
            and (key != "cover" or property_id not in COVER_SOURCES)
            and missing(property_id)
        ):
            clean[key] = None
            if key == "group_by":
                for option in ("group_order", "hidden_groups"):
                    if option in config:
                        clean[option] = []
    for key in ("property_widths", "property_wrap_limits", "calculations"):
        if key in config:
            clean[key] = {prop: value for prop, value in config[key].items() if not missing(prop)}
    if config.get("visible_properties") is not None:
        clean["visible_properties"] = [p for p in config["visible_properties"] if not missing(p)]
    if "sorts" in config:
        clean["sorts"] = [sort for sort in config["sorts"] if not missing(sort["property"])]
    if config.get("filter"):
        clean["filter"] = _prune_filter(config["filter"], missing)
    for key in ("frozen", "subgroup_by", "nest_by"):
        if config.get(key) and missing(config[key]):
            clean[key] = None
    if config.get("colors"):
        clean["colors"] = [
            rule
            for rule in config["colors"]
            if not missing(rule["property"]) and not (rule["target"] and missing(rule["target"]))
        ]
    return clean


def has_missing_properties(config: dict[str, Any], schema: Schema) -> bool:
    return _prune_config(config, lambda property_id: schema.get(property_id) is None) != config


async def _readable_relation_group_keys(
    computer: Computer, prop: Property, keys: list[str | None]
) -> set[str | None]:
    rows = await computer.related_rows(prop, _uuids(keys))
    return {None, *(str(row.id) for row in rows)}


async def visible_config(
    computer: Computer, schema: Schema, config: dict[str, Any], *, project_id: uuid.UUID
) -> dict[str, Any]:
    """The configuration of a view as a reader is shown it: the unreadable relation keys
    left out of the saved group order and hidden groups, and the filter as
    :func:`visible_filter` shows it (``project_id``: that of the database)."""
    prop = schema.get(config.get("group_by") or "")
    if prop is not None and prop.type is T.RELATION:
        readable = await _readable_relation_group_keys(
            computer,
            prop,
            [key for option in _GROUP_KEY_OPTIONS for key in config.get(option, [])],
        )
        config = {
            **config,
            **{
                option: [key for key in config.get(option, []) if key in readable]
                for option in _GROUP_KEY_OPTIONS
            },
        }
    if config.get("filter"):
        config = {
            **config,
            "filter": await visible_filter(
                computer, schema, config["filter"], project_id=project_id
            ),
        }
    return config


HIDDEN_ROW, HIDDEN_PAGE = query.HIDDEN_ROW, query.HIDDEN_PAGE
# What the operand of a condition suspended by a change of type named, by the type it was
# written for: kept as its ``reference``.
REFERENCES = query.REFERENCE_OPERANDS


def _filter_leaves(node: Any) -> list[dict[str, Any]]:
    if not isinstance(node, Mapping):
        return []
    for join in ("and", "or"):
        if join in node:
            children = node[join] if isinstance(node[join], list) else []
            return [leaf for child in children for leaf in _filter_leaves(child)]
    return [node]  # type: ignore[list-item]


async def _hidden_conditions(
    computer: Computer,
    schema: Schema,
    node: Any,
    project_id: uuid.UUID | None,
) -> list[dict[str, Any]]:
    """The conditions of a saved filter that name a row or a page the reader cannot read: a
    relation or page condition, and a condition awaiting repair whose operand is the id of
    such a row or page (its property may no longer be the one it was written for). A page
    counts as readable only while it is a standalone page of the project of the database
    (``project_id``), the only place the rows look for it."""
    operands: dict[str, list[dict[str, Any]]] = {}
    linked: list[dict[str, Any]] = []
    suspended_rows: list[dict[str, Any]] = []
    hidden: list[dict[str, Any]] = []
    for leaf in _filter_leaves(node):
        value = leaf.get("value")
        if not isinstance(value, str):
            continue
        if value == query.THIS_PAGE:
            continue
        prop = schema.get(str(leaf.get("property")), deleted=True)
        reference = leaf.get("reference")
        if leaf.get("needs_repair"):
            if reference == "page":
                linked.append(leaf)
            elif reference == "row":
                suspended_rows.append(leaf)
            elif reference != "literal" and query.has_reference_operand(leaf):
                # Older suspended operands have no trustworthy type.
                hidden.append(leaf)
        elif prop is not None and prop.type is T.RELATION:
            operands.setdefault(prop.id, []).append(leaf)
        elif prop is not None and prop.type is T.PAGE:
            linked.append(leaf)
        elif (
            prop is not None
            and prop.type is T.MENTION
            and _uuids([value])
            and not await computer.mentions([value])
        ):
            # A person or a day hides nothing.
            hidden.append(leaf)
    if linked and project_id is not None:
        pages = await computer.linked_pages([leaf["value"] for leaf in linked], project_id)
        readable = {str(page.id) for page in pages}
        hidden.extend(leaf for leaf in linked if leaf["value"] not in readable)
    for property_id, leaves in operands.items():
        prop = schema.get(property_id, deleted=True)
        assert prop is not None
        rows = await computer.related_rows(prop, _uuids([leaf["value"] for leaf in leaves]))
        readable = {str(row.id) for row in rows}
        hidden.extend(leaf for leaf in leaves if leaf["value"] not in readable)
    if project_id is None:
        hidden.extend(linked)
    if suspended_rows:
        ids = _uuids([leaf["value"] for leaf in suspended_rows])
        await computer.load_rows(ids)
        readable = set()
        for row_id in ids:
            row = computer.rows.get(row_id)
            if isinstance(row, RowData):
                computer.consume(row)
                readable.add(str(row.id))
        hidden.extend(leaf for leaf in suspended_rows if leaf["value"] not in readable)
    order = {id(leaf): index for index, leaf in enumerate(_filter_leaves(node))}
    return sorted(hidden, key=lambda leaf: order[id(leaf)])


_PAGES = (T.PAGE, T.MENTION)


def _hidden_marker(schema: Schema, leaf: Mapping[str, Any]) -> str:
    if leaf.get("needs_repair") is True:
        return HIDDEN_PAGE if leaf.get("reference") == REFERENCES[T.PAGE] else HIDDEN_ROW
    prop = schema.get(str(leaf.get("property")), deleted=True)
    return HIDDEN_PAGE if prop is not None and prop.type in _PAGES else HIDDEN_ROW


def saved_rollup_filter(tree: Any, schema: Schema) -> Any:
    """Project a stored filter onto today's schema, keeping incompatible operands for repair."""
    if tree is None:
        return None
    for join in ("and", "or"):
        if join in tree:
            return {join: [saved_rollup_filter(child, schema) for child in tree[join]]}
    prop = schema.get(tree["property"], deleted=True)
    if prop and query.rollup_condition_fits(prop, tree):
        return tree
    return {**tree, "needs_repair": True}


async def rollup_filter_context(
    computer: Computer, schema: Schema, prop: Property
) -> tuple[Schema, uuid.UUID | None]:
    relation = schema.get(prop.config.get("relation_property_id"), deleted=True)
    databases = _uuids([relation.config.get("database_id")]) if relation else []
    if not databases:
        return Schema([]), None
    target_schema = await computer.schema(databases[0])
    place = computer.database_places[databases[0]]
    return target_schema, place[0] if place else None


async def visible_rollup_property(computer: Computer, schema: Schema, prop: Property) -> Property:
    """Hide reference operands in the configuration just as in a saved view."""
    tree = prop.config.get("filter")
    if prop.type is not T.ROLLUP or not tree:
        return prop
    related_schema, project = await rollup_filter_context(computer, schema, prop)
    visible = await visible_filter(
        computer, related_schema, saved_rollup_filter(tree, related_schema), project_id=project
    )
    return replace(prop, config={**prop.config, "filter": visible})


async def visible_filter(
    computer: Computer,
    schema: Schema,
    node: Any,
    *,
    project_id: uuid.UUID | None,
) -> Any:
    """``node`` with each operand naming a row or a page the reader cannot read replaced by
    :data:`HIDDEN_ROW` or :data:`HIDDEN_PAGE`, for showing it only: saved back, the
    condition is kept as it was (:func:`clean_saved_filter`)."""
    if not node:
        return node
    hidden = {id(leaf) for leaf in await _hidden_conditions(computer, schema, node, project_id)}

    def redact(current: dict[str, Any]) -> dict[str, Any]:
        for join in ("and", "or"):
            if join in current:
                return {join: [redact(child) for child in current[join]]}
        if id(current) not in hidden:
            return current
        return {**current, "value": _hidden_marker(schema, current)}

    return redact(node) if hidden else node


async def clean_saved_filter(
    computer: Computer,
    schema: Schema,
    saved: Any,
    edited: Any,
    *,
    project_id: uuid.UUID | None,
    record_references: bool = False,
    require_all: bool = True,
) -> Any:
    """Validate the edit against what the reader saw, then restore each kept operand once."""
    shown = await visible_filter(computer, schema, saved, project_id=project_id)
    originals = _filter_leaves(saved)
    hidden = [
        (index, original, visible)
        for index, (original, visible) in enumerate(
            zip(originals, _filter_leaves(shown), strict=True)
        )
        if visible != original
    ]
    cleaned = (
        query.clean_filter(
            edited,
            schema,
            previous=shown,
            hidden_markers=[visible for _, _, visible in hidden],
            record_references=record_references,
        )
        if edited is not None
        else None
    )
    leaves = _filter_leaves(cleaned)
    markers = [leaf for leaf in leaves if leaf.get("value") in query.HIDDEN_OPERANDS]
    # Match markers for conditions that must be kept before those that may be replaced.
    pending = []
    for index, original, visible in hidden:
        blind_replacement = (
            original.get("needs_repair") is True
            and "reference" not in original
            and len(leaves) == len(originals)
            and leaves[index].get("property") == original["property"]
            and not leaves[index].get("needs_repair")
            and leaves[index].get("value") not in query.HIDDEN_OPERANDS
        )
        pending.append((blind_replacement, visible, original))
    for blind_replacement, visible, original in sorted(pending, key=lambda entry: entry[0]):
        if visible in markers:
            marker = markers.pop(markers.index(visible))
            marker["value"] = original["value"]
        elif require_all and not blind_replacement:
            raise ApiError(
                422,
                "database_view.hidden_filter_conditions",
                "The filter has conditions on rows or pages you cannot read: keep them to save it.",
            )
    return cleaned


MAX_GROUP_KEYS = 500


def _merge_group_keys(
    original: list[str | None], edited: list[str | None], readable: set[str | None]
) -> list[str | None]:
    preserved = set(original) - readable
    result = [key for key in edited if key not in preserved]
    # Keep unreadable keys in their original slots, appending if the list got shorter.
    for index, key in enumerate(original):
        if key in preserved:
            result.insert(index, key)
    # The merged list keeps the limit of a saved one.
    return result[:MAX_GROUP_KEYS]


async def clear_relation_group_keys(
    session: AsyncSession, database_id: uuid.UUID, property_id: str
) -> None:
    """Discard group keys when the relation target changes or a conversion crosses types."""
    detached = DatabaseView.config[DETACHED_VIEW_OPTIONS]["options"]
    saved = await session.scalars(
        select(DatabaseView).where(
            DatabaseView.database_id == database_id,
            or_(
                DatabaseView.config["group_by"].astext == property_id,
                detached["group_by"].astext == property_id,
            ),
        )
    )
    for view in saved:
        config, detached_ids = _restorable_config(view)
        config.update(group_order=[], hidden_groups=[])
        _save_config(view, config, detached_ids)


def _restorable_config(view: DatabaseView) -> tuple[dict[str, Any], set[str]]:
    detached = view.config.get(DETACHED_VIEW_OPTIONS, {})
    return {**view.active_config, **detached.get("options", {})}, set(
        detached.get("properties", [])
    )


def _save_config(
    view: DatabaseView, config: dict[str, Any], detached_ids: set[str], *, bump: bool = True
) -> None:
    """Keep the original values of changed options so lists and filter trees restore in order."""
    active = _prune_config(config, detached_ids.__contains__) if detached_ids else config.copy()
    options = {key: value for key, value in config.items() if value != active.get(key)}
    if options:
        active[DETACHED_VIEW_OPTIONS] = {"properties": sorted(detached_ids), "options": options}
    if active != view.config:
        if bump and active.get("filter") != view.config.get("filter"):
            view.filter_revision += 1
        view.config = active


def _move_visible_property(
    config: dict[str, Any],
    detached_ids: set[str],
    schema: Schema,
    move: Mapping[str, Any],
    *,
    visibility: bool | None = None,
) -> None:
    active_ids = {prop.id for prop in schema.active if prop.type is not T.TITLE}
    order = config.get("visible_properties")
    if order is None:
        # The default view includes every property, including deleted ones on restore.
        order = [prop.id for prop in schema.all if prop.type is not T.TITLE]
        detached_ids.update(set(order) - active_ids)
    visible_ids = active_ids.intersection(order)
    property_id, before_id = move["property_id"], move.get("before_id")
    if property_id not in active_ids:
        raise invalid("The column must be an active property other than the title")
    if visibility and property_id in visible_ids:
        # Showing an already visible column also leaves the implicit schema order implicit.
        return
    if visibility is None and property_id not in visible_ids:
        raise invalid("Only a visible property other than the title can be moved")
    if before_id is not None and (before_id == property_id or before_id not in visible_ids):
        raise invalid("The destination must be another visible property other than the title")

    reordered = [prop for prop in order if prop != property_id]
    index = reordered.index(before_id) if before_id is not None else len(reordered)
    if visibility is not False:
        reordered.insert(index, property_id)
    config["visible_properties"] = reordered


async def sync_property_references(
    session: AsyncSession,
    database_id: uuid.UUID,
    schema: Schema,
    *,
    deleted: str | None,
    restored: str | None,
    expired: set[str],
) -> None:
    """Update views while the owning database's schema is locked for a property change.

    The views of pages in the trash of views follow too: they come back with their blocks.
    """
    for view in await session.scalars(
        select(DatabaseView)
        .where(
            DatabaseView.database_id == database_id,
            DatabaseView.deleted_at.is_(None) | DatabaseView.page_id.is_not(None),
        )
        .order_by(DatabaseView.id)
        .execution_options(populate_existing=True)
    ):
        config, detached_ids = _restorable_config(view)
        if deleted is not None and _prune_config(config, lambda prop: prop == deleted) != config:
            detached_ids.add(deleted)
        if expired_ids := detached_ids & expired:
            config = _prune_config(config, expired_ids.__contains__)
        detached_ids.difference_update(expired)
        if restored is not None and restored in detached_ids:
            detached_ids.remove(restored)
            active = _prune_config(config, detached_ids.__contains__)
            without_restored = _prune_config(config, lambda prop: prop == restored)
            # Older views may have accepted rules over the limit while a property was deleted.
            # Keep their current rules and restore the property without its overflowing option.
            previous = _prune_config(without_restored, detached_ids.__contains__)
            for key, clean in _QUERY_OPTIONS.items():
                if active.get(key) and active.get(key) != previous.get(key):
                    try:
                        clean(active[key], schema)
                    except ApiError:
                        config[key] = without_restored.get(key)
        _save_config(view, config, detached_ids)


def _property(schema: Schema, value: Any, kinds: frozenset[PropertyType], what: str) -> str | None:
    if value is None:
        return None
    prop = schema.get(str(value))
    if prop is None or prop.type not in kinds:
        raise invalid(f"{what} must be a property of type {', '.join(sorted(kinds))}")
    return prop.id


def _keys(value: Any, what: str) -> list[str | None]:
    if not isinstance(value, list) or len(value) > MAX_GROUP_KEYS:
        raise invalid(f"{what} is a list of group keys")
    if not all(item is None or (isinstance(item, str) and len(item) <= 64) for item in value):
        raise invalid(f"{what} is a list of group keys")
    return list(dict.fromkeys(value))


def clean_config(
    config: Mapping[str, Any], schema: Schema, previous: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The full configuration of a view: ``previous`` with the keys of ``config`` replaced."""

    result = {**default_config(), **(previous or {})}
    if "group_by" in config and config["group_by"] != result["group_by"]:
        old_group = schema.get(result["group_by"] or "")
        new_group = schema.get(str(config["group_by"]))
        if any(prop is not None and prop.type is T.RELATION for prop in (old_group, new_group)):
            result.update(group_order=[], hidden_groups=[])
    if config.get("group_dates_by", result["group_dates_by"]) != result["group_dates_by"]:
        # The keys of the other dates mean nothing here.
        result.update(group_order=[], hidden_groups=[])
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
        elif key == "property_wrap_limits":
            if not isinstance(value, Mapping) or not all(
                schema.get(str(k)) is not None
                and (v == "all" or (type(v) is int and v in (1, 2, 3)))
                for k, v in value.items()
            ):
                raise invalid('property_wrap_limits maps properties to 1, 2, 3 or "all"')
            value = {str(k): v for k, v in value.items()}
        elif key == "filter":
            value = query.clean_filter(value, schema, previous=result["filter"]) if value else None
        elif key == "sorts":
            value = query.clean_sorts(value, schema)
        elif key == "subgroup_by":
            value = _property(schema, value, query.GROUPABLE, "subgroup_by")
        elif key == "nest_by":
            if value is not None and not query.nests(schema.get(str(value)), schema):
                raise invalid("nest_by is a two-way relation of the database to itself, or null")
        elif key == "frozen":
            if value is not None and schema.get(str(value)) is None:
                raise invalid("frozen is a property of this database, or null")
        elif key == "colors":
            value = query.clean_colors(value, schema)
        elif key == "group_by":
            value = _property(schema, value, query.GROUPABLE, "group_by")
        elif key == "group_dates_by":
            if value not in query.GROUP_DATES_BY:
                raise invalid("group_dates_by is day, week, month or year")
        elif key in _GROUP_KEY_OPTIONS:
            value = _keys(value, key)
        elif key == "date_property":
            value = _property(schema, value, _DATE_TYPES, "date_property")
        elif key == "place_property":
            value = _property(schema, value, frozenset({T.PLACE}), "place_property")
        elif key == "cover":
            if value not in COVER_SOURCES:
                value = _property(schema, value, frozenset({T.FILES}), "cover")
        elif key == "chart":
            value = clean_chart(value, schema) if value is not None else None
        elif key == "calculations":
            value = calculations.clean_calculations(value, schema)
        elif key == "default_template":
            if value is not None:
                try:
                    value = str(uuid.UUID(str(value)))
                except ValueError:
                    raise invalid("default_template is the id of a row template, or null") from None
        elif key == "row_open":
            if value not in ("side", "center", "full"):
                raise invalid("row_open is side, center or full")
        elif key == "row_limit":
            if value is not None and (type(value) is not int or value not in (10, 25, 50, 100)):
                raise invalid("row_limit is 10, 25, 50, 100 or null")
        elif key == "card_size":
            if value not in ("small", "medium", "large"):
                raise invalid("card_size is small, medium or large")
        elif not isinstance(value, bool):
            raise invalid(f"{key} is true or false")
        result[key] = value
    return result


def _suspend_filter(
    node: dict[str, Any], property_id: str, reference: str | None
) -> dict[str, Any] | None:
    """Return the suspended tree when it references the property."""
    for join in ("and", "or"):
        if join in node:
            replacements = [_suspend_filter(child, property_id, reference) for child in node[join]]
            if any(replacement is not None for replacement in replacements):
                return {
                    join: [
                        replacement if replacement is not None else child
                        for child, replacement in zip(node[join], replacements, strict=True)
                    ]
                }
            return None
    if node["property"] == property_id:
        suspended = {**node, "needs_repair": True}
        if not node.get("needs_repair") and (reference is not None or _uuids([node.get("value")])):
            suspended["reference"] = reference or "literal"
        return suspended
    return None


async def suspend_property_filters(
    session: AsyncSession,
    database_id: uuid.UUID,
    property_id: str,
    written_for: PropertyType,
    *,
    restore: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep conditions intact and snapshot affected filters for conversion undo. A condition
    on a relation or a page keeps what its operand names (``written_for``: the type of the
    property before the change), so the operand stays hidden from those who cannot read it."""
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
    changed_at = datetime.now(UTC)
    for view in await session.scalars(statement):
        before = view.config["filter"]
        previous = (restore or {}).get(str(view.id))
        # Older snapshots lack a revision that can confirm the view was untouched.
        if isinstance(previous, Mapping) and view.updated_at == datetime.fromisoformat(
            previous["updated_at"]
        ):
            after = previous["filter"]
        else:
            after = _suspend_filter(before, property_id, REFERENCES.get(written_for))
            if after is None:
                continue
        view.config = {**view.config, "filter": after}
        view.filter_revision += 1
        view.updated_at = changed_at
        changes[str(view.id)] = {"filter": before, "updated_at": changed_at.isoformat()}
    return changes


async def list_views(
    session: AsyncSession, database_id: uuid.UUID, *, owned: bool = False
) -> list[DatabaseView]:
    """The database's own views; with ``owned``, also the views that belong to pages."""
    statement = select(DatabaseView).where(
        DatabaseView.database_id == database_id, DatabaseView.deleted_at.is_(None)
    )
    if not owned:
        statement = statement.where(DatabaseView.page_id.is_(None))
    views = await session.scalars(
        statement.order_by(
            DatabaseView.position, DatabaseView.created_at, DatabaseView.id
        ).execution_options(populate_existing=True)
    )
    return list(views)


async def list_deleted_views(
    session: AsyncSession, database_id: uuid.UUID, limit: int = 20
) -> list[DatabaseView]:
    """The views of the database last deleted, without those of pages, which leave and come
    back with their blocks."""
    return list(
        await session.scalars(
            select(DatabaseView)
            .where(
                DatabaseView.database_id == database_id,
                DatabaseView.deleted_at.is_not(None),
                DatabaseView.page_id.is_(None),
            )
            .order_by(DatabaseView.deleted_at.desc(), DatabaseView.id)
            .limit(limit)
        )
    )


async def get_view(
    session: AsyncSession,
    found: DatabaseAccess,
    view_id: uuid.UUID,
    *,
    for_update: bool = False,
    deleted: bool = False,
    owned: bool = False,
) -> DatabaseView:
    """One of the database's own views; with ``owned``, also one that belongs to a page."""
    view = await session.get(
        DatabaseView, view_id, populate_existing=True, with_for_update=for_update
    )
    if (
        view is None
        or view.database_id != found.id
        or (view.deleted_at is not None) != deleted
        or (view.page_id is not None and not owned)
    ):
        raise not_found("View")
    return view


async def sync_page_views(
    session: AsyncSession, page_id: uuid.UUID, snapshot: Any, *, previous: Any = None
) -> None:
    """Put the views of a page in step with its blocks, as its content is stored.

    A view whose block left the page (it was in ``previous``, the content replaced) goes to
    the trash of views, and comes back with its block (an undo, a restored revision). A new
    view no block shows yet is left alone for a while, as its block may not have been
    stored yet; after that it goes too.
    """
    shown = document.block_targets(snapshot, document.DATABASE_VIEW_BLOCK, document.VIEW_ATTRIBUTE)
    before = document.block_targets(previous, document.DATABASE_VIEW_BLOCK, document.VIEW_ATTRIBUTE)
    now = datetime.now(UTC)
    await session.execute(
        update(DatabaseView)
        .where(
            DatabaseView.page_id == page_id,
            DatabaseView.deleted_at.is_not(None),
            DatabaseView.id.in_(shown),
        )
        .values(deleted_at=None)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(DatabaseView)
        .where(
            DatabaseView.page_id == page_id,
            DatabaseView.deleted_at.is_(None),
            DatabaseView.id.not_in(shown),
            DatabaseView.id.in_(before) | (DatabaseView.created_at < now - _UNSHOWN_GRACE),
        )
        .values(deleted_at=now)
        .execution_options(synchronize_session=False)
    )


async def copy_page_views(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    snapshot: Any,
    *,
    databases: Mapping[str, str],
    user_id: uuid.UUID | None,
) -> dict[str, str]:
    """Copy the views the blocks of a page show to the page copied from it: old id to new id.

    A view of a database copied along with the page (``databases``: old id to new id) is
    copied into that database, without the options of its deleted properties, as the
    database's own views are.
    """
    shown = document.block_targets(snapshot, document.DATABASE_VIEW_BLOCK, document.VIEW_ATTRIBUTE)
    if not shown:
        return {}
    copies: dict[str, DatabaseView] = {}
    for view in await session.scalars(
        select(DatabaseView)
        .where(
            DatabaseView.id.in_(shown),
            DatabaseView.page_id == source_id,
            DatabaseView.deleted_at.is_(None),
        )
        .order_by(DatabaseView.id)
    ):
        database_id = databases.get(str(view.database_id))
        copies[str(view.id)] = DatabaseView(
            database_id=uuid.UUID(database_id) if database_id else view.database_id,
            page_id=target_id,
            name=view.name,
            layout=view.layout,
            config=deepcopy(view.active_config if database_id else view.config),
            created_by_id=user_id,
        )
    session.add_all(copies.values())
    await session.flush()
    return {old: str(new.id) for old, new in copies.items()}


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


async def _hold_page(
    session: AsyncSession,
    found: DatabaseAccess,
    page_id: uuid.UUID,
    *,
    source_id: uuid.UUID | None = None,
) -> tuple[DatabaseAccess, DatabaseView | None]:
    """Before a change to the view of a page: hold the projects of the page and of the
    database, and of the page of ``source_id`` (the view a new one starts from), in one order
    as for a change of their content (no move, level change or trash runs in between), then
    the database, and check again that the person edits the page and reads the database and
    the source, which is read again as it is now."""
    workspace_id = found.page.workspace_id
    page = await pages.find_page(session, found.principal, page_id)
    if page is None or page.page.workspace_id != workspace_id:
        raise not_found("Page")
    held = {page_id: page.page.project_id, found.id: found.page.project_id}
    source_page = None
    if source_id is not None:
        source_page = await session.scalar(
            select(DatabaseView.page_id).where(DatabaseView.id == source_id)
        )
        if source_page is not None:
            owner = await pages.find_page(session, found.principal, source_page)
            if owner is None or owner.page.workspace_id != workspace_id:
                raise not_found("View")
            held[source_page] = owner.page.project_id
    for project_id in sorted(set(held.values())):
        if not await permissions.lock_active_tenancy(session, workspace_id, project_id):
            raise not_found("Page")
    await load_database(session, found.id, for_share=True)
    await permissions.lock_membership(session, found.principal, workspace_id)
    fresh = await pages.get_page(session, found.principal, page_id, Role.EDITOR, in_trash=False)
    database = await get_database(session, found.principal, found.id, Role.VIEWER)
    readable = {page_id: fresh.page.project_id, found.id: database.page.project_id}
    source = None
    if source_id is not None:
        source = await session.get(
            DatabaseView, source_id, populate_existing=True, with_for_update={"read": True}
        )
        if (
            source is None
            or source.deleted_at is not None
            or source.database_id != found.id
            or source.page_id != source_page
        ):
            raise not_found("View")
        if source_page is not None:
            owner = await pages.find_page(session, found.principal, source_page)
            if owner is None:
                raise not_found("View")
            readable[source_page] = owner.page.project_id
    if readable != held:
        raise conflict("The page was moved in the meantime: try again")
    return database, source


def _unlocked_copy(source: DatabaseView) -> dict[str, Any]:
    """The settings a new view starts from: someone copies a locked view to change it."""
    return {**deepcopy(source.config), "locked": False}


async def create_view(
    session: AsyncSession,
    found: DatabaseAccess,
    *,
    name: str,
    layout: DatabaseViewLayout,
    config: Mapping[str, Any] | None = None,
    page_id: uuid.UUID | None = None,
    source: DatabaseView | None = None,
    filter_revision: int | None = None,
    schema_version: int | None = None,
) -> DatabaseView:
    """A view of the database, or, with ``page_id``, of a block in that page.

    The view of a page can start from ``source``, a view of the same database the person
    reads, as it is saved (with what the person cannot see of its filter, and conditions
    awaiting repair): ``config`` then changes it as :func:`update_view` does, a filter
    based on ``filter_revision`` of the source and ``schema_version``.

    The caller makes sure that the person may edit that page; the database is only read. The
    source is read again under the locks of the change, and must still be readable then.
    """
    if page_id is None:
        permissions.ensure_role(found.access, Role.EDITOR)
    else:
        if layout is DatabaseViewLayout.FORM:
            raise invalid("A form is a view of the database itself")
        found, source = await _hold_page(
            session, found, page_id, source_id=source.id if source else None
        )
        if source is not None and source.layout is DatabaseViewLayout.FORM:
            raise invalid("A form is a view of the database itself")
    database = await load_database(session, found.id, for_share=True)
    schema = Schema(database.properties)
    position = 0
    if page_id is None:
        position = await session.scalar(
            select(func.coalesce(func.max(DatabaseView.position), -1) + 1).where(
                DatabaseView.database_id == found.id,
                DatabaseView.deleted_at.is_(None),
                DatabaseView.page_id.is_(None),
            )
        )
    view = DatabaseView(
        database_id=found.id,
        name=_name(name),
        layout=layout,
        position=position or 0,
        config=_unlocked_copy(source) if source else clean_config(config or {}, schema),
        filter_revision=source.filter_revision if source else 0,
        created_by_id=found.access.user_id,
        page_id=page_id,
    )
    session.add(view)
    await session.flush()
    await _record(session, found, "database_view.create", view, audit=True)
    if source is not None and config:
        changes = {
            "config": config,
            "filter_revision": filter_revision,
            "schema_version": schema_version,
        }
        view = await update_view(session, found, view, changes)
    return view


async def duplicate_view(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID, name: str
) -> DatabaseView:
    permissions.ensure_role(found.access, Role.EDITOR)
    await load_database(session, found.id, for_update=True)
    source = await get_view(session, found, view_id, for_update=True)
    active = await list_views(session, found.id)
    view = DatabaseView(
        database_id=found.id,
        name=_name(name),
        layout=source.layout,
        config=_unlocked_copy(source),
        created_by_id=found.access.user_id,
    )
    active.insert(active.index(source) + 1, view)
    for position, item in enumerate(active):
        item.position = position
    session.add(view)
    await session.flush()
    await _record(session, found, "database_view.create", view, audit=True)
    return view


def _ensure_unlocked(view: DatabaseView, changes: Mapping[str, Any]) -> None:
    """Refuse to change the settings of a locked view, unless the same change unlocks it."""
    if not view.config.get("locked"):
        return
    patch = changes.get("config") or {}
    if patch.get("locked") is False:
        return
    if (
        patch.keys() - {"locked"}
        or changes.get("repair_missing_properties")
        or changes.get("layout") not in (None, view.layout)
        or any(changes.get(key) is not None for key in _SETTING_CHANGES)
    ):
        raise ApiError(
            409,
            "database_view.locked",
            "This view is locked: unlock it to change its settings.",
        )


async def update_view(
    session: AsyncSession,
    found: DatabaseAccess,
    view: DatabaseView,
    changes: Mapping[str, Any],
) -> DatabaseView:
    """Rename, change the layout, or update the configuration of a view.

    For the view of a page, the caller makes sure that the person may edit that page.
    """
    owned = view.page_id is not None
    if view.page_id is None:
        permissions.ensure_role(found.access, Role.EDITOR)
    else:
        found, _ = await _hold_page(session, found, view.page_id)
    patch = changes.get("config")
    database = await load_database(session, found.id, for_share=True)
    view = await get_view(session, found, view.id, for_update=True, owned=owned)
    _ensure_unlocked(view, changes)
    if patch is not None and "filter" in patch:
        if (
            changes.get("filter_revision") != view.filter_revision
            or changes.get("schema_version") != database.schema_version
        ):
            raise ApiError(
                409,
                "database_view.filter_revision_conflict",
                "The saved filter or schema has changed. Reload the view and try again.",
            )
        view.filter_revision += 1
    if changes.get("name") is not None:
        view.name = _name(changes["name"])
    if changes.get("layout") is not None:
        layout = DatabaseViewLayout(changes["layout"])
        if layout != view.layout and DatabaseViewLayout.FORM in (layout, view.layout):
            raise invalid("Create a separate view to change between forms and other layouts")
        view.layout = layout
    repair = changes.get("repair_missing_properties", False)
    move = changes.get("move_visible_property")
    wrap = changes.get("set_property_wrap_limit")
    width = changes.get("set_property_width")
    visibility = changes.get("set_property_visibility")
    if repair or any(item is not None for item in (patch, move, wrap, width, visibility)):
        schema = Schema(database.properties)
        config, detached_ids = _restorable_config(view)
        if repair:
            config = _prune_config(
                config, lambda prop: prop not in detached_ids and schema.get(prop) is None
            )
        if patch is not None:
            if "group_by" in patch and config.get("group_by") in detached_ids:
                config.update(group_order=[], hidden_groups=[])
            next_config = clean_config(
                {k: v for k, v in patch.items() if k != "filter"}, schema, config
            )
            if "filter" in patch:
                next_config["filter"] = await clean_saved_filter(
                    Computer(session, Reader(found.principal)),
                    schema,
                    view.active_config.get("filter"),
                    patch["filter"] or None,
                    project_id=found.page.project_id,
                )
            group_by = next_config["group_by"]
            prop = schema.get(group_by or "", deleted=True)
            if prop is not None and prop.type is T.RELATION and group_by == config.get("group_by"):
                old_keys = {key: config.get(key, []) for key in _GROUP_KEY_OPTIONS if key in patch}
                if any(old_keys.values()):
                    readable = await _readable_relation_group_keys(
                        Computer(session, Reader(found.principal)),
                        prop,
                        [key for keys in old_keys.values() for key in keys],
                    )
                    for key, original in old_keys.items():
                        next_config[key] = _merge_group_keys(original, next_config[key], readable)
            if detached_ids and "sorts" in patch:
                next_config["sorts"] = _merge_sorts(
                    config.get("sorts", []), next_config["sorts"], detached_ids
                )
            if detached_ids and "filter" in patch and config.get("filter"):
                next_config["filter"] = _merge_filter(
                    config["filter"], next_config["filter"], detached_ids
                )
            if detached_ids:
                for key, clean in _QUERY_OPTIONS.items():
                    if key in patch and next_config[key]:
                        try:
                            clean(next_config[key], schema, include_deleted=True)
                        except ApiError as error:
                            raise ApiError(
                                422,
                                "database_view.detached_query_rules",
                                "Rules for deleted properties count toward this view's limits. "
                                "Remove a filter condition or sort before saving.",
                            ) from error
            for key in ("property_widths", "property_wrap_limits", "calculations"):
                if key in patch:
                    next_config[key].update(
                        (prop, value)
                        for prop, value in config.get(key, {}).items()
                        if prop in detached_ids
                    )
            if "visible_properties" in patch and next_config["visible_properties"] is not None:
                # Legacy clients replace the active order. Keep detached columns before
                # their next surviving neighbour, including columns from the default order.
                old = config.get("visible_properties")
                if old is None:
                    old = [prop.id for prop in schema.all if prop.type is not T.TITLE]
                    detached_ids.update(prop.id for prop in schema.all if prop.deleted_at)
                order = next_config["visible_properties"]
                anchor = len(order)
                for prop in reversed(old):
                    if prop in detached_ids:
                        order.insert(anchor, prop)
                    elif prop in order:
                        anchor = order.index(prop)
            config = next_config
        if move is not None:
            _move_visible_property(config, detached_ids, schema, move)
        if visibility is not None:
            _move_visible_property(
                config, detached_ids, schema, visibility, visibility=visibility["visible"]
            )
        for operation, key, field in (
            (width, "property_widths", "width"),
            (wrap, "property_wrap_limits", "limit"),
        ):
            if operation is not None:
                property_id = operation["property_id"]
                if schema.get(property_id) is None:
                    raise invalid(
                        "Column settings must refer to an active property of this database"
                    )
                config[key] = {**config.get(key, {}), property_id: operation[field]}
        _save_config(view, config, detached_ids, bump=patch is None or "filter" not in patch)
    await session.flush()
    await _record(session, found, "database_view.update", view, audit=repair)
    return view


async def move_view(
    session: AsyncSession, found: DatabaseAccess, view: DatabaseView, before_id: uuid.UUID | None
) -> None:
    permissions.ensure_role(found.access, Role.EDITOR)
    await load_database(session, found.id, for_update=True)
    view = await get_view(session, found, view.id)
    others = [other for other in await list_views(session, found.id) if other.id != view.id]
    ids = [other.id for other in others]
    if before_id is not None and before_id not in ids:
        raise not_found("View to place this one before")
    others.insert(ids.index(before_id) if before_id else len(others), view)
    for position, other in enumerate(others):
        other.position = position
    await session.flush()


async def view_history_state(
    session: AsyncSession, found: DatabaseAccess, view_id: uuid.UUID
) -> change_history.Snapshot:
    await session.execute(select(Page.id).where(Page.id == found.id).with_for_update(read=True))
    return await change_history.snapshot(
        session,
        change_history.revisions(Page, Page.id == found.id),
        change_history.revisions(Database, Database.id == found.id),
        change_history.revisions(DatabaseView, DatabaseView.id == view_id),
        change_history.revisions(DatabaseForm, DatabaseForm.id == view_id),
    )


async def delete_view(
    session: AsyncSession,
    found: DatabaseAccess,
    view: DatabaseView,
    *,
    replay: change_history.Replay | None = None,
    undo_token: str | None = None,
) -> datetime:
    permissions.ensure_role(found.access, Role.EDITOR)
    if replay is not None:
        await pages.lock_for_content(session, found.page_access)
    await load_database(session, found.id, for_update=True)
    if replay is not None:
        found = await recheck_schema_edit(session, found)
        action = await replay.start(
            await view_history_state(session, found, view.id),
            "view.delete",
            str(view.id),
            undo_token,
        )
    view = await get_view(session, found, view.id, for_update=True)
    count = await session.scalar(
        select(func.count()).where(
            DatabaseView.database_id == found.id,
            DatabaseView.deleted_at.is_(None),
            DatabaseView.page_id.is_(None),
        )
    )
    if (count or 0) <= 1:
        if undo_token is not None:
            raise change_history.changed()
        raise conflict("A database keeps at least one view")
    await _record(session, found, "database_view.delete", view, audit=True)
    view.deleted_at = datetime.now(UTC)
    if view.layout is DatabaseViewLayout.FORM and (
        form := await session.get(DatabaseForm, view.id)
    ):
        form.settings = {**form.settings, "enabled": False}
        form.token_hash = form.token_encrypted = form.confirmed_digest = None
        form.confirmed_by_id = None
    view.filter_revision += 1
    await session.flush()
    if replay is not None:
        replay.finish(
            action, await view_history_state(session, found, view.id), "view.restore", str(view.id)
        )
    return view.deleted_at


async def restore_view(
    session: AsyncSession,
    found: DatabaseAccess,
    view_id: uuid.UUID,
    *,
    replay: change_history.Replay | None = None,
    undo_token: str | None = None,
) -> DatabaseView:
    permissions.ensure_role(found.access, Role.EDITOR)
    await pages.lock_for_content(session, found.page_access)
    await load_database(session, found.id, for_update=True)
    found = await recheck_schema_edit(session, found)
    if replay is not None:
        action = await replay.start(
            await view_history_state(session, found, view_id),
            "view.restore",
            str(view_id),
            undo_token,
        )
    view = await get_view(session, found, view_id, for_update=True, deleted=True)
    view.deleted_at = None
    await session.flush()
    await _record(session, found, "database_view.restore", view, audit=True)
    if replay is not None:
        replay.finish(
            action, await view_history_state(session, found, view_id), "view.delete", str(view_id)
        )
    return view
