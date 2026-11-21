"""Personal assignments shared by My tasks, Home, Inbox and MCP."""

import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import CTE, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only

from syna import permissions
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.pages.models import Page
from syna.permissions import Principal
from syna.workspaces.models import Project, Role


class HomePageItem(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_slug: str
    project_name: str
    title: str
    updated_at: datetime


class HomeAssignedRow(HomePageItem):
    database_title: str
    due: str | None
    version: int
    status_property: str | None
    previous_status: str | bool | None
    complete_status: str | bool | None
    schema_version: int


class AssignedTask(HomeAssignedRow):
    database_id: uuid.UUID
    project_id: uuid.UUID
    status_name: str | None


async def assigned_rows(
    session: AsyncSession, principal: Principal, scope: CTE, *, database_id: uuid.UUID | None = None
) -> list[AssignedTask]:
    parent = aliased(Page)
    # Match the caller only in live person properties, never in a relation, text or deleted field.
    prop = func.jsonb_array_elements(Database.properties).table_valued("value")
    definition = prop.c.value.cast(JSONB)
    assigned = (
        select(1)
        .select_from(prop)
        .where(
            definition["type"].astext == "person",
            definition["deleted_at"].astext.is_(None),
            or_(
                Database.task_settings["assigned_property"].astext.is_(None),
                definition["id"].astext == Database.task_settings["assigned_property"].astext,
            ),
            DatabaseRow.values[definition["id"].astext].contains([str(principal.user_id)]),
        )
        .correlate(Database, DatabaseRow)
        .exists()
    )
    stmt = (
        select(Page, Project, parent, Database, DatabaseRow, scope.c.role)
        .join_from(
            Page,
            scope,
            permissions.content_visible(principal, scope, Page.project_id, Page.level_rank),
        )
        .join(Project, Project.id == Page.project_id)
        .join(parent, parent.id == Page.parent_id)
        .join(Database, Database.id == parent.id)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(
            permissions.content_visible(principal, scope, parent.project_id, parent.level_rank),
            parent.trashed_at.is_(None),
            Page.trashed_at.is_(None),
            assigned,
        )
        .options(
            load_only(
                Page.title,
                Page.project_id,
                Page.workspace_id,
                Page.level_rank,
                Page.trashed_at,
                Page.updated_at,
            ),
            load_only(
                parent.title,
                parent.project_id,
                parent.workspace_id,
                parent.level_rank,
                parent.trashed_at,
            ),
        )
        .order_by(Page.updated_at.desc(), Page.id)
    )
    if database_id is not None:
        stmt = stmt.where(Database.id == database_id)
    items = []
    for page, project, parent_page, database, row, role in await session.execute(stmt):
        schema = Schema(database.properties)
        active = schema.active
        date = next((p for p in active if p.type == PropertyType.DATE), None)
        due = (row.values.get(date.id) or {}).get("start") if date else None
        status = next((p for p in active if p.type == PropertyType.STATUS), None)
        settings = database.task_settings
        done = schema.get(settings["done_property"]) if "done_property" in settings else status
        complete: list[str | bool] = []
        if done and done.type is PropertyType.STATUS:
            status = done
            if "done_property" in settings:
                option = done.option(settings.get("done_option"))
                complete = [option["id"]] if option else []
            else:
                complete = [o["id"] for o in done.options if o.get("group") == "complete"]
        elif done and done.type is PropertyType.CHECKBOX and not settings.get("done_option"):
            complete = [True]
        previous = row.values.get(done.id) if done and complete else None
        if previous in complete:
            continue
        option = status.option(row.values.get(status.id)) if status else None
        items.append(
            AssignedTask(
                id=page.id,
                workspace_id=page.workspace_id,
                project_id=project.id,
                project_slug=project.slug,
                project_name=project.name,
                title=page.title,
                updated_at=page.updated_at,
                database_id=parent_page.id,
                database_title=parent_page.title,
                status_name=option["name"] if option else None,
                due=due,
                version=row.version,
                schema_version=database.schema_version,
                status_property=done.id if done and complete else None,
                previous_status=previous,
                complete_status=complete[0]
                if complete and role.at_least(Role.EDITOR) and not principal.read_only
                else None,
            )
        )
    return items
