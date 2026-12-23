"""Locked pages: an editor protects a finished page from changes made by mistake.

While a page is locked its title, look and content stay as they are for everybody, editors
and agents included. Comments, sharing, moving and the trash go on as usual, and any editor
can unlock it: the lock prevents accidents, it is not a permission.
"""

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from syna import events, permissions
from syna.errors import ApiError
from syna.pages.models import Page, PageKind
from syna.workspaces.models import Role

if TYPE_CHECKING:
    from syna.pages.service import PageAccess

LOCKABLE_KINDS = frozenset({PageKind.DOC, PageKind.HTML})


async def is_locked(session: AsyncSession, page_id: uuid.UUID) -> bool:
    return bool(await session.scalar(select(Page.locked_at).where(Page.id == page_id)))


async def require_unlocked(session: AsyncSession, page_id: uuid.UUID) -> None:
    if await is_locked(session, page_id):
        raise ApiError(409, "page.locked", "This page is locked: unlock it before changing it")


async def set_locked(session: AsyncSession, found: "PageAccess", locked: bool) -> None:
    from syna.pages import service

    if found.page.kind not in LOCKABLE_KINDS:
        raise ApiError(409, "page.lock_unsupported", "Only documents and HTML pages can be locked")
    found = await service.lock_for_content(session, found, allow_locked=True)
    permissions.ensure_role(found.access, Role.EDITOR)
    page = await session.get_one(
        Page,
        found.page.id,
        options=[undefer(Page.locked_at), undefer(Page.locked_by_id)],
        populate_existing=True,
        with_for_update={"key_share": True},
    )
    if (page.locked_at is not None) == locked:
        return
    page.locked_at = datetime.now(UTC) if locked else None
    page.locked_by_id = found.access.user_id if locked else None
    await session.flush()
    await events.emit(
        session,
        "page.lock" if locked else "page.unlock",
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
    )
