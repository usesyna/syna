"""The databases of a project at a glance: their columns, their rows and what relates them.

Everything is what the reader can open: a database out of their reach is not listed, and a
relation towards one shows as the column it is, exactly as in the table, with nothing about
what is at the other end.
"""

import uuid
from contextlib import suppress
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.access import Reader
from syna.databases.compute import Used
from syna.databases.models import Database
from syna.databases.properties import PropertyType, Schema, default_schema
from syna.pages.models import Page, PageKind
from syna.permissions import Principal

# Databases drawn on one map, by title: past it a map is no longer a glance.
MAP_DATABASES = 100


class MapColumn(BaseModel):
    id: str
    name: str
    type: PropertyType


class MapDatabase(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int
    columns: list[MapColumn] = Field(description="Empty for a database of another project.")
    rows: int | None = Field(
        description="Rows the caller can read; null for a database of another project."
    )


class MapRelation(BaseModel):
    database_id: uuid.UUID
    property_id: str
    to_database_id: uuid.UUID
    to_property_id: str | None = Field(
        description="The relation at the other end, for one that goes both ways."
    )


class DatabaseMap(BaseModel):
    databases: list[MapDatabase] = Field(
        description="Those of the project, then those of other projects they relate to."
    )
    relations: list[MapRelation]
    has_more: bool = Field(description="Whether the project has more databases than shown.")


def _schema(properties: list[dict[str, Any]] | None) -> Schema:
    """Of a database made as a page, the default one until its first change stores it."""
    return Schema(default_schema() if properties is None else properties)


def _relations(schema: Schema) -> dict[str, uuid.UUID]:
    """The database each relation of a schema leads to."""
    targets = {}
    for prop in schema.active:
        if prop.type is PropertyType.RELATION:
            with suppress(ValueError):
                targets[prop.id] = uuid.UUID(str(prop.config.get("database_id")))
    return targets


def readable_rows(reader: Reader, project_id: uuid.UUID) -> Select:
    """The rows of the databases of a project the reader can read."""
    return select(Page.id, Page.project_id, Page.level_rank, Page.parent_id).where(
        Page.kind == PageKind.ROW,
        Page.trashed_at.is_(None),
        reader.project_rows_visible(project_id),
    )


async def database_map(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    *,
    used: Used | None = None,
) -> DatabaseMap:
    """The map of a project the caller can open (checked by who calls). ``used`` receives the
    rows it counts."""
    reader = Reader(principal)
    readable = (
        Page.kind == PageKind.DATABASE,
        Page.trashed_at.is_(None),
        reader.can_read(Page.project_id, Page.level_rank, Page.audience_id),
    )
    found = (
        await session.execute(
            select(Page, Database.properties)
            .outerjoin(Database, Database.id == Page.id)
            .where(Page.project_id == project_id, *readable)
            .order_by(Page.title, Page.id)
            .limit(MAP_DATABASES + 1)
        )
    ).all()
    has_more = len(found) > MAP_DATABASES
    own = {page.id: (page, _schema(properties)) for page, properties in found[:MAP_DATABASES]}

    targets = {
        (database_id, property_id): target
        for database_id, (_, schema) in own.items()
        for property_id, target in _relations(schema).items()
    }
    others: dict[uuid.UUID, Page] = {}
    # Of the relations of another project, only which of them are the other end of one here.
    back: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
    for page, properties in await session.execute(
        select(Page, Database.properties)
        .outerjoin(Database, Database.id == Page.id)
        .where(
            Page.id.in_(set(targets.values()) - set(own)),
            Page.project_id != project_id,
            *readable,
        )
        .order_by(Page.title, Page.id)
    ):
        others[page.id] = page
        for property_id, target in _relations(_schema(properties)).items():
            back[page.id, property_id] = target
    counts: dict[uuid.UUID, int] = {}
    if own:
        rows = readable_rows(reader, project_id).where(Page.parent_id.in_(own))
        if used is not None:
            await used.count(session, rows)
        counted = rows.with_only_columns(Page.parent_id, func.count()).group_by(Page.parent_id)
        for parent_id, count in await session.execute(counted):
            counts[parent_id] = count

    ends = targets | back
    relations: list[MapRelation] = []
    drawn: set[tuple[uuid.UUID, str]] = set()
    for (database_id, property_id), target in targets.items():
        if target not in own and target not in others:
            continue
        if (database_id, property_id) in drawn:
            continue
        # The two ends of a relation that goes both ways are one line.
        prop = own[database_id][1].get(property_id)
        other = prop.config.get("related_property_id") if prop is not None else None
        if ends.get((target, other or "")) != database_id:
            other = None
        if other is not None:
            drawn.add((target, other))
        relations.append(
            MapRelation(
                database_id=database_id,
                property_id=property_id,
                to_database_id=target,
                to_property_id=other,
            )
        )

    def shown(page: Page, schema: Schema | None) -> MapDatabase:
        return MapDatabase(
            id=page.id,
            project_id=page.project_id,
            title=page.title,
            icon=page.icon,
            level_rank=page.level_rank,
            columns=[
                MapColumn(id=prop.id, name=prop.name, type=prop.type)
                for prop in (schema.active if schema else ())
            ],
            rows=counts.get(page.id, 0) if schema else None,
        )

    return DatabaseMap(
        databases=[shown(page, schema) for page, schema in own.values()]
        + [shown(page, None) for page in others.values()],
        relations=relations,
        has_more=has_more,
    )
