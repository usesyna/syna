"""Copying a database: its schema, views and templates, and optionally its rows.

A database that leads to another one (a relation, a rollup) cannot be copied on its own:
the copy would point at the rows of the original, or at nothing. Only a *simple* database
(see :func:`is_simple`) is copied; the page duplicate leaves the others out and says so.

The copy is a new database page with its own rows, under the parent the caller names, at the
level of the original. Property, option and view ids are kept, so the views and the values of
the rows keep their meaning; rows are numbered again from 1. Computed and automatic values are
computed for the copy as for any database, and a row keeps only the references its copier can
read (``rows.copyable_values``).
"""

import copy
import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import status
from sqlalchemy import true
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.databases import pull_requests, row_access, rows, views
from syna.databases.access import DatabaseAccess
from syna.databases.models import Database, DatabaseRow, DatabaseTemplate, DatabaseView
from syna.databases.properties import Property, PropertyType, Schema, without_source
from syna.errors import ApiError
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, ProjectAccess

# Properties that lead to the rows of another database.
_LINKING = frozenset({PropertyType.RELATION, PropertyType.ROLLUP})


def is_simple(properties: list[dict[str, Any]]) -> bool:
    """Whether a database stands on its own: none of its properties leads to another database."""
    return not any(
        prop.get("type") in _LINKING and not prop.get("deleted_at") for prop in properties
    )


async def copy_database(
    session: AsyncSession,
    principal: Principal,
    source: DatabaseAccess,
    *,
    access: ProjectAccess,
    parent_id: uuid.UUID | None,
    title: str,
    with_rows: bool,
) -> tuple[Page, Mapping[uuid.UUID, uuid.UUID], Mapping[str, str]]:
    """Copy a simple database; returns the new page, the new id of each row copied (by the id
    of the original, in order) and the new id of each view (by the id of the original).

    The body of a row is not copied here: it can show a database or a view that is copied in
    the same go, and must point at its copy. The caller copies the bodies once it has every
    mapping (:func:`syna.pages.service.copy_content`).

    The caller checked that the database is simple and that it reads every row it copies.
    """
    if source.page.audience_id is not None and source.database.restricted_to is None:
        # Brought in for some people only: a copy would be open to the project.
        raise ApiError(
            status.HTTP_409_CONFLICT, "page.private_copy", "Private pages cannot be duplicated"
        )
    [page] = await pages.create_pages(
        session,
        principal,
        access,
        entries=[(title, source.page.icon)],
        kind=PageKind.DATABASE,
        parent_id=parent_id,
        level_rank=source.page.level_rank,
        full_width=source.page.full_width,
    )
    page.show_subpages = source.page.show_subpages
    page.show_backlinks = source.page.show_backlinks
    await dependencies.inherit(session, source.page, page.id)
    database = Database(
        id=page.id,
        description=source.database.description,
        task_settings=copy.deepcopy(source.database.task_settings or {}),
        page_layout=source.database.page_layout,
        # A copy is read by no more people: its rows take their readers as they are created.
        restricted_by=source.database.restricted_by,
        restricted_to=source.database.restricted_to,
        # Properties deleted and waiting for their restore are not part of the copy.
        properties=[
            pull_requests.copied(copy.deepcopy(prop))
            for prop in without_source(source.database.properties)
            if not prop.get("deleted_at")
        ],
        next_number=1,
    )
    session.add(database)
    await row_access.sync_people(session, page.id)
    view_ids: dict[str, str] = {}
    copies: list[DatabaseView] = []
    for view in await views.list_views(session, source.id):
        new = DatabaseView(
            database_id=page.id,
            name=view.name,
            layout=view.layout,
            position=view.position,
            config=copy.deepcopy(view.active_config),
            created_by_id=access.user_id,
        )
        session.add(new)
        await session.flush()
        view_ids[str(view.id)] = str(new.id)
        copies.append(new)
    template_ids: dict[str, str] = {}
    for template in await rows.list_templates(session, source.id):
        copied_template = DatabaseTemplate(
            database_id=page.id,
            name=template.name,
            title=template.title,
            icon=template.icon,
            values=copy.deepcopy(template.values),
            body=template.body,
            state=await rows.template_state(session, template.id),
            position=template.position,
            created_by_id=access.user_id,
        )
        session.add(copied_template)
        await session.flush()
        template_ids[str(template.id)] = str(copied_template.id)
    for new in copies:
        if (chosen := new.config.get("default_template")) is not None:
            new.config = {**new.config, "default_template": template_ids.get(chosen)}
    await session.flush()
    await events.emit(
        session,
        "database.create",
        workspace_id=page.workspace_id,
        target_type="database",
        target_id=page.id,
        metadata={"project_id": page.project_id, "level_rank": page.level_rank},
        payload={"title": title},
    )
    copied: dict[uuid.UUID, uuid.UUID] = {}
    if with_rows:
        copied = await _copy_rows(
            session, principal, source, DatabaseAccess(page, access, database, principal)
        )
    return page, copied, view_ids


async def _copy_rows(
    session: AsyncSession, principal: Principal, source: DatabaseAccess, target: DatabaseAccess
) -> dict[uuid.UUID, uuid.UUID]:
    """Copy the rows of a database one after the other, in their order: title, icon, cover,
    values and level, without the body. Returns the new id of each row by the id of the original."""
    from syna.pages.duplicate import copy_cover

    schema = Schema(target.database.properties)
    found = await session.execute(
        pages.visible_pages(principal)
        .with_only_columns(Page, DatabaseRow)
        .join(DatabaseRow, DatabaseRow.id == Page.id)
        .where(
            Page.parent_id == source.id,
            Page.trashed_at.is_(None),
            # A row kept for some people stays out, as a private page does: only a property
            # that the copy has too gives the copy of the row its readers.
            true() if source.database.restricted_by is not None else ~row_access.has_own_audience(),
        )
        .order_by(DatabaseRow.position.asc().nulls_last(), Page.id)
    )
    copied: dict[uuid.UUID, uuid.UUID] = {}
    for row_page, row in found.all():
        values = await rows.copyable_values(
            session, principal, schema, row.values, project_id=target.page.project_id
        )
        row_id = await rows.create_row(
            session,
            principal,
            target,
            title=row_page.title,
            icon=row_page.icon,
            values=values,
            level_rank=row_page.level_rank,
            full_width=row_page.full_width,
            copied=True,
            settled=True,
        )
        copy = await session.get_one(Page, row_id)
        copy.show_subpages = row_page.show_subpages
        copy.show_backlinks = row_page.show_backlinks
        copy.page_layout = row_page.page_layout
        await copy_cover(session, target.access, row_page, copy)
        copied[row_page.id] = row_id
    return copied


def schema_of(found: DatabaseAccess) -> Schema:
    return Schema(found.database.properties)


__all__ = ["Property", "copy_database", "is_simple", "schema_of"]
