"""Databases of the sample company: properties, views and rows, through the database services.

Rows are created in batches, as an import does (one live event for the batch, the
memory mirror left to the sweeper); a row with its own level or a body of text is
created on its own, in its place.
"""

import uuid
from typing import Any

from syna.databases import rows, views
from syna.databases import service as databases
from syna.databases.access import get_database
from syna.databases.models import DatabaseViewLayout
from syna.databases.properties import TITLE_ID, Property, PropertyType, Schema
from syna.pages import mirror
from syna.sample.content import SampleContext, once

type Json = dict[str, Any]


async def _config(context: SampleContext, schema: Schema, spec: Json) -> Json:
    """The configuration of a property of the data, with names turned into ids."""
    config: Json = {
        key: value
        for key, value in spec.items()
        if key in ("format", "precision", "expression", "two_way", "related_property_name")
    }
    if "options" in spec:
        config["options"] = [
            option if isinstance(option, dict) else {"name": option} for option in spec["options"]
        ]
    if spec["type"] == "relation":
        config["database_id"] = str(context.pages[spec["to"]])
    if spec["type"] == "rollup":
        relation = schema.by_name(spec["relation"])
        assert relation is not None, spec["relation"]
        other = await get_database(
            context.session,
            context.principal(spec.get("by", "admin")),
            uuid.UUID(relation.config["database_id"]),
        )
        related = Schema(other.database.properties)
        target = related.by_name(spec["target"])
        assert target is not None, spec["target"]
        config.update(
            relation_property_id=relation.id,
            target_property_id=target.id,
            function=spec["function"],
            filter=_filter_ids(related, spec["filter"]) if spec.get("filter") else None,
        )
    return config


def _value(context: SampleContext, prop: Property, value: Any) -> Any:
    """A value of the data as the database takes it: personas, rows, days ago become ids, dates."""
    if prop.type is PropertyType.PERSON:
        return [str(context.user(persona)) for persona in _listed(value)]
    if prop.type is PropertyType.DATE:
        return context.when(value).date().isoformat()
    if prop.type is PropertyType.RELATION:
        return [str(context.pages[key]) for key in _listed(value) if key in context.pages]
    return value


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _filter_ids(schema: Schema, node: Json) -> Json:
    for join in ("and", "or"):
        if join in node:
            return {join: [_filter_ids(schema, child) for child in node[join]]}
    prop = schema.by_name(node["property"])
    assert prop is not None, node["property"]
    return {**node, "property": prop.id}


def _view_config(schema: Schema, config: Json) -> Json:
    """The configuration of a view of the data, with property names turned into ids."""

    def named(name: str) -> str:
        prop = schema.by_name(name)
        assert prop is not None, name
        return prop.id

    result = dict(config)
    if result.get("filter"):
        result["filter"] = _filter_ids(schema, result["filter"])
    for key in ("group_by", "date_property"):
        if result.get(key):
            result[key] = named(result[key])
    if "calculations" in result:
        result["calculations"] = {named(name): fn for name, fn in result["calculations"].items()}
    if "sorts" in result:
        result["sorts"] = [
            {"property": named(sort["property"]), "direction": sort.get("direction", "ascending")}
            for sort in result["sorts"]
        ]
    if result.get("visible_properties"):
        result["visible_properties"] = [named(name) for name in result["visible_properties"]]
    return result


async def _build(context: SampleContext, spec: Json) -> uuid.UUID:
    session = context.session
    persona = spec["by"]
    principal = context.principal(persona)
    found = await databases.create_database(
        session,
        principal,
        await context.access(persona, spec["project"]),
        title=spec["title"],
        icon=spec.get("icon"),
        description=spec.get("description", ""),
        parent_id=context.pages[spec["parent"]] if spec.get("parent") else None,
        level_rank=spec.get("level"),
    )
    context.pages[spec["key"]] = found.id
    if spec.get("title_name"):
        await databases.update_property(
            session, principal, found, TITLE_ID, name=spec["title_name"]
        )
    for prop in spec["properties"]:
        schema = Schema(found.database.properties)
        await databases.add_property(
            session,
            principal,
            found,
            name=prop["name"],
            type=PropertyType(prop["type"]),
            config=await _config(context, schema, {**prop, "by": persona}),
        )
    schema = Schema(found.database.properties)
    table = spec.get("table")
    if table:
        [first, *_] = await views.list_views(session, found.id)
        await views.update_view(
            session,
            found,
            first,
            {
                "name": table["name"],
                "config": _view_config(schema, table.get("config", {})),
                "filter_revision": first.filter_revision,
                "schema_version": found.database.schema_version,
            },
        )
    for view in spec.get("views", []):
        config = _view_config(schema, view.get("config", {}))
        if view.get("group_by"):
            config["group_by"] = schema.by_name(view["group_by"]).id
        await views.create_view(
            session,
            found,
            name=view["name"],
            layout=DatabaseViewLayout(view["layout"]),
            config=config,
        )
    await _add_rows(context, found, principal, schema, spec)
    await mirror.sync_page(session, found.id)
    return found.id


async def _add_rows(
    context: SampleContext, found: Any, principal: Any, schema: Schema, spec: Json
) -> None:
    session = context.session
    batch: list[tuple[Json, tuple[str, Json]]] = []

    async def flush() -> None:
        if batch:
            ids = await rows.create_rows(
                session, principal, found, [entry for _, entry in batch], defer_mirror=True
            )
            for (row, _), row_id in zip(batch, ids, strict=True):
                if row.get("key"):
                    context.pages[row["key"]] = row_id
            batch.clear()

    for row in spec["rows"]:
        values: Json = {}
        for name, value in row.get("values", {}).items():
            prop = schema.by_name(name)
            assert prop is not None, name
            values[prop.id] = _value(context, prop, value)
        if row.get("level") is None and not row.get("body"):
            batch.append((row, (row["title"], values)))
            continue
        await flush()
        row_id = await rows.create_row(
            session,
            principal,
            found,
            title=row["title"],
            values=values,
            level_rank=row.get("level"),
            body=row["body"].strip() if row.get("body") else None,
        )
        # Searchable at once, like the pages of the sample.
        await mirror.sync_page(session, row_id)
        if row.get("key"):
            context.pages[row["key"]] = row_id
    await flush()


async def add_databases(context: SampleContext) -> None:
    for spec in context.data["databases"]["databases"]:
        await _build(context, spec)


async def add_tracking(context: SampleContext) -> None:
    """The databases a software company keeps (``tracking``): once each, see ``once``."""
    for spec in context.data["tracking"]["databases"]:
        made = await once(
            context,
            f"database:{spec['key']}",
            "database",
            spec["title"],
            lambda spec=spec: _build(context, spec),
            projects=[spec["project"]],
            pages=[spec.get("parent"), *spec.get("needs", [])],
        )
        if made is not None:
            context.pages[spec["key"]] = made
