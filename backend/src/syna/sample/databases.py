"""Databases of the sample company: properties, views and rows, through the database services."""

from typing import Any

from syna.databases import rows, views
from syna.databases import service as databases
from syna.databases.models import DatabaseViewLayout
from syna.databases.properties import Property, PropertyType, Schema
from syna.pages import mirror
from syna.sample.content import SampleContext

type Json = dict[str, Any]


def _property(spec: Json) -> Json:
    config: Json = {}
    if "options" in spec:
        config["options"] = [
            option if isinstance(option, dict) else {"name": option} for option in spec["options"]
        ]
    return {"name": spec["name"], "type": spec["type"], "config": config}


def _value(context: SampleContext, prop: Property, value: Any) -> Any:
    """A value of the data as the database takes it: personas and days ago become ids and dates."""
    if prop.type is PropertyType.PERSON:
        return [str(context.user(persona)) for persona in _listed(value)]
    if prop.type is PropertyType.DATE:
        return context.when(value).date().isoformat()
    return value


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


async def add_databases(context: SampleContext) -> None:
    session = context.session
    for spec in context.data["databases"]["databases"]:
        persona = spec["by"]
        principal = context.principal(persona)
        found = await databases.create_database(
            session,
            principal,
            await context.access(persona, spec["project"]),
            title=spec["title"],
            description=spec.get("description", ""),
            parent_id=context.pages[spec["parent"]] if spec.get("parent") else None,
            level_rank=spec.get("level"),
            properties=[_property(prop) for prop in spec["properties"]],
        )
        context.pages[spec["key"]] = found.id
        schema = Schema(found.database.properties)
        for view in spec.get("views", []):
            config = {}
            if view.get("group_by"):
                config["group_by"] = schema.by_name(view["group_by"]).id
            await views.create_view(
                session,
                found,
                name=view["name"],
                layout=DatabaseViewLayout(view["layout"]),
                config=config,
            )
        for row in spec["rows"]:
            values = {}
            for name, value in row.get("values", {}).items():
                prop = schema.by_name(name)
                assert prop is not None, name
                values[prop.id] = _value(context, prop, value)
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
        await mirror.sync_page(session, found.id)
