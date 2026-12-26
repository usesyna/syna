"""Pages in the memory: every page has a mirror item that always reflects it.

The mirror (a memory item of kind ``page``, see ``syna.memory.service.mirror_page``)
has the project, level, title and plain text of its page, so pages are searchable
and citable like any other memory. The page decides everything; the mirror
follows, in two ways:

* What can widen who reads the mirror, or hide it, is applied **in the
  transaction of the page change**, by subscribers of the ``page.*`` events:
  creating, renaming, moving (also with the subtree to another project),
  changing the level (also the descendants raised with it), trashing, restoring
  and purging. There is never a moment in which the mirror is more readable
  than its page.
* A caller that creates many pages at once (the import of a database) may ask
  for the mirror to be deferred (``defer_mirror`` in the payload of
  ``page.create``): it marks the pages, and the sweeper mirrors them within
  minutes. Until then they have no mirror, which nobody can read.
* The content arrives continuously while a page is edited. ``page.change_content``
  only marks the page (``memory_sync_requested_at``, in the same transaction as
  the stored content) and enqueues a job a few seconds later with an idempotency
  key: a burst of edits becomes one job that mirrors the final text and refreshes
  the references of the page. The mark is the source of truth: a sweeper
  enqueues the pages that stayed marked, so a lost job loses nothing.

A trashed page has no readable mirror and a purged page leaves nothing.
"""

import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import replace
from datetime import timedelta
from typing import Any

from pydantic_core import to_jsonable_python
from sqlalchemy import (
    String,
    and_,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, events, jobs, permissions
from syna.auth.models import User
from syna.db import matches_ids
from syna.memory import service as memory
from syna.memory.content import UNKNOWN_WRITER, Provenance
from syna.memory.models import WHITEBOARD_SOURCE_TYPE, MemoryItem, MemoryItemInputs, MemoryKind
from syna.pages import dates, references
from syna.pages.models import Page, PageKind
from syna.pages.service import _subtree, memory_writer
from syna.workspaces import service as workspaces

__all__ = ["MIRROR_DELAY", "backfill", "sync_page"]

# How long after a change the job runs: edits that arrive meanwhile share it.
MIRROR_DELAY = timedelta(seconds=5)
SYNC_TASK = "pages.sync_memory"
# Pages restored together whose mirrors come back in the same transaction; more of them (the
# rows of a large database) are marked, and return within minutes.
MIRRORED_AT_ONCE = 500

_STRUCTURE_ACTIONS = (
    "page.create",
    "page.rename",
    "page.move",
    "page.change_level",
    "page.change_privacy",
    "page.trash",
    "page.restore",
    "page.purge",
)

# Text that a kind of page adds to its mirror, set by the domain that owns the kind
# (``syna.databases``: the values of a row). It must not go above the page's level.
body_providers: dict[PageKind, Callable[[AsyncSession, uuid.UUID], Awaitable[str]]] = {}
# How a kind of page renders its title at the start of that text (a row): a rename is then
# no rewrite of the page.
title_lines: dict[PageKind, Callable[[str | None], str]] = {}

_COLUMNS = (
    Page.id,
    Page.kind,
    Page.project_id,
    Page.level_rank,
    Page.audience_id,
    Page.title,
    Page.created_by_id,
    Page.updated_at,
    Page.memory_sync_requested_at,
    Page.memory_sync_writer,
    Page.trashed_at,
    Page.content_text,
    Page.content_json,
)


def sync_key(page_id: uuid.UUID) -> str:
    return f"page-memory:{page_id}"


async def _mirror(session: AsyncSession, page: Any, writer: Provenance = UNKNOWN_WRITER) -> None:
    """Make the mirror equal to the page, as the database has it now."""
    if page.trashed_at is not None:
        await memory.remove_page_mirror(session, page.id)
        return
    body = page.content_text
    provider = body_providers.get(page.kind)
    if provider is not None:
        body = "\n\n".join(part for part in (await provider(session, page.id), body) if part)
    mirror = await memory.mirror_page(
        session,
        page_id=page.id,
        project_id=page.project_id,
        level_rank=page.level_rank,
        audience_id=page.audience_id,
        title=page.title or None,
        body=body,
        author_user_id=page.created_by_id,
        writer=writer,
        updated_at=page.updated_at,
        # The mark is set with every stored change of the text, a rename never sets it: the
        # text is as old as the mark, while the page is waiting for this refresh.
        written_at=page.memory_sync_requested_at or page.updated_at,
        title_line=title_lines.get(page.kind),
        mark=page.memory_sync_requested_at,
    )

    inputs = list(
        await session.scalars(
            select(derived.block_inputs.c.input_id)
            .distinct()
            .where(derived.block_inputs.c.page_id == page.id)
        )
    )
    if inputs:
        statement = insert(MemoryItemInputs).values(id=mirror.id, input_ids=inputs)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[MemoryItemInputs.id], set_={"input_ids": inputs}
            )
        )
    else:
        await session.execute(delete(MemoryItemInputs).where(MemoryItemInputs.id == mirror.id))


async def _mirror_pages(
    session: AsyncSession, page_ids: list[uuid.UUID], writer: Provenance
) -> None:
    await session.flush()
    rows = await session.execute(
        select(*_COLUMNS).where(matches_ids(Page.id, page_ids)).with_for_update()
    )
    for page in rows.all():
        await _mirror(session, page, writer)


async def _waiting_writer(session: AsyncSession, stored: dict[str, Any] | None) -> Provenance:
    """Who restored a page that waited for its mirror; unknown once the account is gone."""
    if stored is None or stored["user_id"] is None:
        return UNKNOWN_WRITER
    user_id = await session.scalar(select(User.id).where(User.id == uuid.UUID(stored["user_id"])))
    return UNKNOWN_WRITER if user_id is None else replace(Provenance(**stored), user_id=user_id)


async def sync_page(session: AsyncSession, page_id: uuid.UUID) -> bool:
    """Refresh the mirror and the references of a page from its stored content.

    The job of ``page.change_content``; the caller commits. The page row is
    locked, so an edit stored meanwhile waits and marks the page again.
    Returns False when the page is gone or its tenancy is inactive.

    The workspace row is locked first, as the removal of a workspace does
    (``lock_workspace_of``): one waits for the other, instead of the removal
    deleting the mirror while this holds the page it cascades to next.
    """
    of_page = select(Page.workspace_id).where(Page.id == page_id)
    if not await workspaces.lock_workspace_of(session, of_page):
        return False
    page = (
        await session.execute(
            select(*_COLUMNS)
            .where(Page.id == page_id, permissions.active_project(Page.project_id))
            .with_for_update()
        )
    ).one_or_none()
    if page is None:
        return False
    await _mirror(session, page, await _waiting_writer(session, page.memory_sync_writer))
    await references.replace(session, page.id, page.content_json)
    await dates.replace(session, page.id, page.content_json)
    await session.execute(
        update(Page)
        .where(Page.id == page.id)
        .values(memory_sync_requested_at=None, memory_sync_writer=None)
        .execution_options(synchronize_session=False)
    )
    return True


async def backfill(session: AsyncSession, *, limit: int = 100) -> int:
    """Sync up to ``limit`` pages that are marked or have no mirror; returns how many.

    For pages that existed before the mirror and for a repair: call it until it
    returns 0, committing in between.
    """
    has_mirror = exists().where(
        MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == cast(Page.id, String)
    )
    ids = await session.scalars(
        select(Page.id)
        .where(
            permissions.active_project(Page.project_id),
            or_(
                Page.memory_sync_requested_at.is_not(None),
                and_(Page.trashed_at.is_(None), ~has_mirror),
            ),
        )
        .order_by(Page.id)
        .limit(limit)
    )
    count = 0
    for page_id in list(ids):
        count += await sync_page(session, page_id)
    return count


async def resume_pending(session: AsyncSession, event: events.Event) -> None:
    pending = select(Page.id).where(
        Page.workspace_id == event.workspace_id,
        permissions.active_project(Page.project_id),
        Page.memory_sync_requested_at.is_not(None),
    )
    if event.action == "project.restore":
        pending = pending.where(Page.project_id == event.target_id)
    for page_id in await session.scalars(pending):
        await jobs.enqueue(session, SYNC_TASK, idempotency_key=sync_key(page_id), page_id=page_id)


events.subscribe(resume_pending, actions=("workspace.restore", "project.restore"))


# --- Event subscribers ------------------------------------------------------


async def _on_structure_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_type != "page" or event.payload.get("defer_mirror"):
        return
    page_ids = event.payload.get("page_ids")
    if page_ids is None:
        page_ids = [uuid.UUID(str(event.target_id))]
        moved = event.metadata
        if event.action == "page.move" and moved["from"]["project_id"] != moved["to"]["project_id"]:
            # The subtree went along: its mirrors change project with it.
            tree = _subtree(page_ids[0])
            page_ids = list(await session.scalars(select(tree.c.id)))
    page_ids = [uuid.UUID(str(page_id)) for page_id in page_ids]
    writer = memory_writer(session, event.actor_user_id, event.actor_token_id)
    if event.action == "page.restore" and len(page_ids) > MIRRORED_AT_ONCE:
        # They are out of the memory: coming back in a few minutes shows nothing to anyone.
        await mark_for_sync(session, page_ids, writer=writer)
        return
    if event.action in ("page.trash", "page.purge"):
        # Only what the memory has: the rows of a large database may not be there yet.
        mirrored = await session.scalars(
            select(MemoryItem.external_id).where(
                MemoryItem.kind == MemoryKind.PAGE,
                MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
                matches_ids(MemoryItem.external_id, [str(page_id) for page_id in page_ids]),
            )
        )
        known = set(mirrored)
        page_ids = [page_id for page_id in page_ids if str(page_id) in known]
    if event.action == "page.purge":
        for page_id in page_ids:
            await memory.remove_page_mirror(session, page_id, purge=True, writer=writer)
        return
    await _mirror_pages(session, page_ids, writer)


async def mark_for_sync(
    session: AsyncSession,
    page_ids: Collection[uuid.UUID],
    *,
    same_text: bool = False,
    writer: Provenance | None = None,
) -> None:
    """Mark pages whose mirror is out of date; the sweeper syncs them within minutes, in the
    name of ``writer`` when given.

    Each statement marks at its own time, not the start of the transaction: a mirror
    refreshed in between took in the marks before it only (``MemoryItem.synced_mark_at``).
    The mark dates the text the mirror takes in: with ``same_text`` (a save that changed the
    formatting only), a page already marked keeps its mark, and the mirror of one that was not
    takes in its new mark at once: its text is the one the mirror shows already."""
    if not page_ids:
        return
    now = func.statement_timestamp()
    values: dict[str, Any] = {
        "memory_sync_requested_at": (
            func.coalesce(Page.memory_sync_requested_at, now) if same_text else now
        )
    }
    if writer is not None:
        values["memory_sync_writer"] = to_jsonable_python(writer)
    marked = await session.execute(
        update(Page)
        .where(matches_ids(Page.id, page_ids))
        .values(**values)
        .returning(Page.id, Page.memory_sync_requested_at, now)
        .execution_options(synchronize_session=False)
    )
    fresh = {str(page_id): mark for page_id, mark, at in marked if same_text and mark == at}
    for external_id, mark in fresh.items():
        # Not an update of the item: it keeps its time.
        await session.execute(
            update(MemoryItem)
            .where(
                MemoryItem.kind == MemoryKind.PAGE,
                MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
                MemoryItem.external_id == external_id,
            )
            .values(synced_mark_at=mark, updated_at=MemoryItem.updated_at)
            .execution_options(synchronize_session=False)
        )


async def request_sync(
    session: AsyncSession, page_id: uuid.UUID, *, same_text: bool = False
) -> None:
    """Mark a page and enqueue the job that refreshes its mirror shortly."""
    from syna.workspaces import invited_mentions

    await mark_for_sync(session, [page_id], same_text=same_text)
    await invited_mentions.note_written(session, page_id)
    await jobs.enqueue(
        session,
        SYNC_TASK,
        idempotency_key=sync_key(page_id),
        delay=MIRROR_DELAY,
        page_id=page_id,
    )


async def _on_content_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_type != "page":
        return
    same_text = event.payload.get("text_changed") is False
    await request_sync(session, uuid.UUID(str(event.target_id)), same_text=same_text)


events.subscribe(_on_structure_change, actions=_STRUCTURE_ACTIONS)
events.subscribe(_on_content_change, actions=["page.change_content"])
