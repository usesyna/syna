"""Row history, review and reversal of automation edits."""

import uuid
from typing import Literal

from sqlalchemy import Text, cast, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.automations import origin, service
from syna.automations.models import AutomationRowChange
from syna.automations.schemas import RowAutomationChangeOut
from syna.databases import rows
from syna.databases.access import DatabaseAccess, get_database, get_row
from syna.databases.models import DatabaseRow
from syna.databases.properties import Schema
from syna.errors import ApiError
from syna.pages import service as pages
from syna.pages.models import Page
from syna.permissions import Principal, Role
from syna.sharing import service as sharing
from syna.sites.models import PublicSite


async def published(session: AsyncSession, page: Page) -> bool:
    """A published page or database can reach readers outside the row's workspace scope."""
    await sharing.lock_audience(session, page.id, publishing=False)
    if await sharing.has_public_link(session, page.id):
        return True
    return (
        await session.scalar(
            select(PublicSite.id).where(
                PublicSite.project_id == page.project_id,
                PublicSite.published_at.is_not(None),
                PublicSite.confirmed["nodes"].has_any(
                    cast([str(id) for id in (page.id, page.parent_id) if id], ARRAY(Text))
                ),
            )
        )
        is not None
    )


def _current(change, row, database) -> bool:
    return (
        row.row is not None
        and row.row.version == change.row_version
        and database.database.schema_version == change.schema_version
        and row.page.updated_at == change.page_updated_at
    )


async def _source_visible(session, principal, change) -> bool:
    if not change.created_row:
        return True
    if change.source_id is None:
        return False
    source = await pages.find_page(session, principal, change.source_id)
    return source is not None and source.page.trashed_at is None


async def history(session: AsyncSession, principal: Principal, row_id: uuid.UUID):
    row = await get_row(session, principal, row_id)
    database = await get_database(session, principal, row.database_id)
    schema = Schema(database.database.properties)
    records = await session.scalars(
        select(AutomationRowChange)
        .where(AutomationRowChange.row_id == row_id)
        .order_by(AutomationRowChange.created_at.desc(), AutomationRowChange.id.desc())
        .limit(50)
    )
    result = []
    for change in records:
        if not await _source_visible(session, principal, change):
            continue
        current = _current(change, row, database)
        if change.state == "pending" and not current:
            continue
        names = await service.readable_rule_names(
            session, principal, [change.rule_id] if change.rule_id else []
        )
        result.append(
            RowAutomationChangeOut(
                id=change.id,
                rule_name=names.get(change.rule_id),
                owner_id=change.owner_id,
                created_at=change.created_at,
                state=change.state,
                created_row=change.created_row,
                property_ids=[key for key in change.proposed if schema.get(key)],
                pending=change.proposed if change.state == "pending" else {},
                can_change=row.access.role.at_least(Role.EDITOR)
                and current
                and change.state in ("applied", "pending"),
            )
        )
    return result


async def review(
    session: AsyncSession,
    principal: Principal,
    row_id: uuid.UUID,
    change_id: uuid.UUID,
    decision: Literal["confirm", "dismiss", "undo"],
) -> None:
    permissions.ensure_browser_session(principal)
    row = await get_row(session, principal, row_id, Role.EDITOR)
    await pages.lock_tree(session, row.page.project_id)
    row = await get_row(session, principal, row_id, Role.EDITOR)
    database = await get_database(session, principal, row.database_id, Role.EDITOR)
    # The body and the properties must still be at the versions this rule changed.
    await rows.lock_row_snapshot(session, row_id)
    change = await session.scalar(
        select(AutomationRowChange)
        .where(AutomationRowChange.id == change_id, AutomationRowChange.row_id == row_id)
        .with_for_update()
    )
    if change is None or not await _source_visible(session, principal, change):
        raise ApiError(404, "database_row.change_not_found", "Row change not found.")
    expected = "applied" if decision == "undo" else "pending"
    if change.state != expected or not _current(change, row, database):
        raise ApiError(409, "database_row.change_stale", "The row changed after this automation.")
    if decision == "dismiss":
        change.state = "dismissed"
    elif decision == "undo" and change.created_row:
        if await pages.has_descendants(session, row.id):
            raise ApiError(
                409, "database_row.change_stale", "The row changed after this automation."
            )
        await rows.trash_row(session, row)
        change.state = "undone"
    else:
        if decision == "confirm" and await published(session, row.page):
            raise ApiError(409, "database_row.change_published", "The row is published.")
        with origin.rule_writes():
            await rows.update_row(
                session,
                principal,
                row,
                values=change.previous if decision == "undo" else change.proposed,
                base_version=change.row_version,
                base_schema_version=change.schema_version,
            )
        change.state = "undone" if decision == "undo" else "applied"
        await session.refresh(row.page, ["updated_at"])
        change.row_version = row.row.version
        change.page_updated_at = row.page.updated_at
    if decision == "dismiss":
        await rows.announce_automation_change(session, row_id)
    await events.emit(
        session,
        f"database_row.{decision}_automation",
        workspace_id=row.page.workspace_id,
        target_type="database_row",
        target_id=row.id,
    )


async def pending_for_rows(
    session: AsyncSession,
    principal: Principal,
    database: DatabaseAccess,
    row_ids: list[uuid.UUID],
) -> dict[uuid.UUID, dict]:
    if not row_ids:
        return {}
    current = (
        pages.visible_pages(principal, project_id=database.page.project_id)
        .with_only_columns(Page.id)
        .where(Page.id.in_(row_ids), Page.trashed_at.is_(None), Page.parent_id == database.id)
    )
    proposals = await session.execute(
        select(
            AutomationRowChange.row_id,
            AutomationRowChange.proposed,
        )
        .join(DatabaseRow, DatabaseRow.id == AutomationRowChange.row_id)
        .join(Page, Page.id == DatabaseRow.id)
        .where(
            AutomationRowChange.row_id.in_(current),
            AutomationRowChange.state == "pending",
            AutomationRowChange.row_version == DatabaseRow.version,
            AutomationRowChange.schema_version == database.database.schema_version,
            AutomationRowChange.page_updated_at == Page.updated_at,
        )
        .order_by(AutomationRowChange.created_at, AutomationRowChange.id)
    )
    pending = {}
    for row_id, values in proposals:
        pending.setdefault(row_id, {}).update(values)
    return pending
