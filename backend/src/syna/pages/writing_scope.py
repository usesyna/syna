"""Check the readership of a cited insertion while its write transaction is open."""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import PersonalAccessToken
from syna.auth.principal import Principal, principal_of_token
from syna.db import SessionLocal
from syna.extensions import registry
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind, mirrored
from syna.pages import service
from syna.pages.models import Page
from syna.sharing.service import share_state
from syna.whiteboards.models import Whiteboard


async def source_items(
    session: AsyncSession, page: Page, ids: list[uuid.UUID]
) -> list[MemoryItem] | None:
    """Check the live origin as well as its asynchronously indexed memory item."""
    items = list(
        await session.scalars(
            select(MemoryItem)
            .where(
                MemoryItem.id.in_(ids),
                MemoryItem.project_id == page.project_id,
                MemoryItem.level_rank <= page.level_rank,
                access.shown(),
            )
            .execution_options(populate_existing=True)
        )
    )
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
    # The caller holds the publication lock. Its serializable snapshot may predate a
    # publication that finished while it waited, so check the link in a fresh snapshot.
    async with SessionLocal() as current:
        if (await share_state(current, page.id)).published:
            return False
    items = await source_items(session, page, ids)
    if items is None:
        return False
    # Same project and sufficient level prove inclusion for ordinary sources. Private
    # audiences and conversation-derived facts also depend on the exact credential.
    if (
        all(
            item.audience_id is None
            and item.kind != MemoryKind.FACT
            and item.source_type != access.CONVERSATION_SOURCE_TYPE
            for item in items
        )
        and not registry.scope_policies
    ):
        return True

    overview = permissions.workspace_access_overview(page.workspace_id).subquery()
    readers = select(overview.c.user_id).where(
        overview.c.project_id == page.project_id, overview.c.clearance_rank >= page.level_rank
    )

    async def qualifies(principal: Principal) -> bool:
        if not await service.find_page(session, principal, page.id):
            return True
        visible = (
            access.readable_items(principal, project_id=page.project_id)
            .where(MemoryItem.id.in_(ids))
            .with_only_columns(MemoryItem.id)
        )
        return set(await session.scalars(visible)) == set(ids)

    for user_id in await session.scalars(readers):
        if not await qualifies(Principal(user_id=user_id, two_step_verified=True)):
            return False
    tokens = select(PersonalAccessToken.id).where(
        PersonalAccessToken.user_id.in_(readers),
        or_(
            PersonalAccessToken.workspace_id.is_(None),
            PersonalAccessToken.workspace_id == page.workspace_id,
        ),
    )
    for token_id in await session.scalars(tokens):
        principal = await principal_of_token(session, token_id)
        if principal and not principal.is_bot and not await qualifies(principal):
            return False
    return True
