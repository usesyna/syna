"""Check whether answer sources fit the access rules of the destination page."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.memory import access
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind, mirrored
from syna.pages.models import Page
from syna.whiteboards.models import Whiteboard


async def source_items(
    session: AsyncSession, page: Page, ids: list[uuid.UUID], *, inserting: bool = False
) -> list[MemoryItem] | None:
    """Check the live origin as well as its asynchronously indexed memory item."""
    query = select(MemoryItem).where(
        MemoryItem.id.in_(ids),
        MemoryItem.project_id == page.project_id,
        MemoryItem.level_rank <= page.level_rank,
        access.shown(),
    )
    if inserting:
        evidence = aliased(MemoryItem)
        conversation_evidence = (
            select(FactEvidence.fact_id)
            .join(evidence, evidence.id == FactEvidence.source_id)
            .where(
                FactEvidence.fact_id == MemoryItem.id,
                evidence.source_type == access.CONVERSATION_SOURCE_TYPE,
            )
            .exists()
        )
        query = query.where(
            MemoryItem.audience_id.is_(None),
            MemoryItem.source_type != access.CONVERSATION_SOURCE_TYPE,
            ~conversation_evidence,
        )
    items = list(await session.scalars(query.execution_options(populate_existing=True)))
    if len(items) != len(set(ids)):
        return None
    for item in items:
        if item.kind != MemoryKind.PAGE:
            continue
        origin = mirrored(item)
        model = Whiteboard if origin.whiteboard_id else Page
        if not await session.scalar(
            select(model.id).where(
                model.id == (origin.whiteboard_id or origin.page_id),
                model.project_id == page.project_id,
                model.level_rank <= page.level_rank,
                model.trashed_at.is_(None),
            )
        ):
            return None
    return items


async def fits_page(session: AsyncSession, page: Page, ids: list[uuid.UUID]) -> bool:
    if not ids:
        return True
    return await source_items(session, page, ids, inserting=True) is not None
