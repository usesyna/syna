"""Read page text and its source tenancy from the same database snapshot."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import derived
from syna.errors import ApiError
from syna.pages import document
from syna.pages.models import Page, PageReference
from syna.workspaces.models import Project

# Stored edges have one row per target and carry no block identity.
ActivePageReference = aliased(
    PageReference,
    select(PageReference).where(~derived.hidden_rules(PageReference.page_id).exists()).subquery(),
)


@dataclass
class Content:
    version: int
    text: str
    snapshot: dict | None
    project_ids: set[uuid.UUID]
    snapshot_only: bool


async def contents(
    session: AsyncSession, page_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, Content]:
    inputs = derived.block_inputs
    hidden = derived.hidden_rules(Page.id).correlate(Page)
    projects = (
        select(inputs.c.project_id)
        .distinct()
        .where(inputs.c.page_id == Page.id, inputs.c.rule_id.not_in(hidden))
        .correlate(Page)
    )
    rows = await session.execute(
        select(
            Page.id,
            Page.version,
            Page.content_text,
            Page.content_json,
            func.array(hidden.distinct().scalar_subquery()).label("hidden"),
            func.array(projects.scalar_subquery()).label("projects"),
            case((hidden.exists(), Page.state)).label("masked_state"),
        ).where(Page.id.in_(page_ids))
    )
    result = {}
    for row in rows:
        text, snapshot = row.content_text, row.content_json
        if row.hidden:
            doc = document.load(row.masked_state)
            document.blank_living_blocks(doc, {str(rule) for rule in row.hidden})
            text, snapshot = document.derive(doc)
        result[row.id] = Content(row.version, text, snapshot, set(row.projects), bool(row.hidden))
    return result


async def content(session: AsyncSession, page_id: uuid.UUID) -> Content:
    return (await contents(session, [page_id]))[page_id]


async def lock_sources(session: AsyncSession, page_id: uuid.UUID) -> None:
    inputs = derived.block_inputs
    await session.execute(
        select(Project.id)
        .where(Project.id.in_(select(inputs.c.project_id).where(inputs.c.page_id == page_id)))
        .order_by(Project.id)
        .with_for_update(read=True)
    )


async def snapshot_only(session: AsyncSession, page_id: uuid.UUID) -> bool:
    return bool(await session.scalar(select(derived.hidden_rules(page_id).exists())))


async def require_writable(session: AsyncSession, page_id: uuid.UUID) -> None:
    if await snapshot_only(session, page_id):
        raise ApiError(409, "page.snapshot_only", "This page is currently read-only")
