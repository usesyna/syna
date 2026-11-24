"""Permission-scoped reads and serialized source changes."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import Principal
from syna.config import get_settings
from syna.errors import ApiError
from syna.files.extract import html_to_text
from syna.html_pages import document
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.workspaces.models import Role


async def get_page(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    minimum: Role = Role.VIEWER,
) -> pages.PageAccess:
    found = await pages.get_page(session, principal, page_id, minimum)
    if found.page.kind is not PageKind.HTML or found.page.trashed_at is not None:
        raise ApiError(404, "html_page.not_found", "HTML page not found")
    return found


async def _stored(session: AsyncSession, found: pages.PageAccess, *, lock: bool = False):
    statement = (
        pages.visible_pages(found.principal)
        .with_only_columns(Page.state, Page.version)
        .where(Page.id == found.page.id, Page.kind == PageKind.HTML, Page.trashed_at.is_(None))
    )
    if lock:
        statement = statement.with_for_update(of=Page, key_share=True)
    stored = (await session.execute(statement)).one_or_none()
    if stored is None:
        raise ApiError(404, "html_page.not_found", "HTML page not found")
    return stored


async def read(session: AsyncSession, found: pages.PageAccess) -> tuple[str, int]:
    stored = await _stored(session, found)
    return document.decode(stored.state), stored.version


async def write(
    session: AsyncSession,
    found: pages.PageAccess,
    source: str,
    *,
    base_revision: int | None = None,
    agent_revision: pages.AgentRevision | None = None,
    restore_id: uuid.UUID | None = None,
) -> int:
    found = await pages.lock_for_content(session, found)
    current = await _stored(session, found, lock=True)
    if base_revision is not None and base_revision != current.version:
        raise ApiError(
            409,
            "page.version_conflict",
            "The HTML page changed. Read it again before writing.",
            params={"current_version": current.version},
        )
    if restore_id is not None:
        revision, _, _ = await pages.get_revision(
            session, found.principal, found.page.id, restore_id
        )
        pages.require_restorable_level(found, revision)
        source = document.decode(revision.state)
    try:
        size = len(source.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ApiError(
            422, "html_page.invalid_source", "The HTML source must be valid UTF-8."
        ) from exc
    limit = get_settings().html_page_max_bytes
    if size > limit:
        raise ApiError(
            413,
            "html_page.too_large",
            "The HTML source exceeds the size limit.",
            params={"max_bytes": limit},
        )
    if restore_id is None and agent_revision is None and source == document.decode(current.state):
        return current.version
    version = await pages.store_content(
        session,
        found.page.id,
        state=document.encode(source),
        text=html_to_text(source).replace("\0", ""),
        snapshot=None,
        editor_id=found.access.user_id,
        agent_revision=agent_revision,
        restored_from_id=restore_id,
        keep_first=True,
    )
    assert version is not None
    return version
