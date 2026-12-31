"""Pages that come from somewhere else, many at once, as they were there.

An import of another product knows more of a page than who creates one here: its id, its dates,
who wrote each version, and who may read it. Nobody is asked whether they may write there, as
for ``service.create_pages``: whoever runs an import may not even see what it brings in. The
rules of the tree hold all the same, and are checked here:

* a page is in the project of its parent, and at least as confidential;
* a page inside one kept for some people is kept for some people too. Which ones is for the
  caller to say, never more than those of the parent: everybody who reaches the project is
  never the answer.

Nothing is announced: no notice, no automation, no line in the audit log for each page. The
caller marks the pages for the memory once they are all there (:func:`mark_all`).
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.db import matches_ids
from syna.pages.models import Page, PageContributor, PageKind, PageRevision
from syna.pages.service import lock_tree


class Misplaced(ValueError):
    """A page would be read by who does not read the one it is in."""


@dataclass(frozen=True, slots=True)
class Parent:
    """Where a page may be put."""

    project_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None


async def parents(
    session: AsyncSession, page_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, Parent]:
    """Of these pages, those that can have others inside: there, and not in the trash."""
    rows = await session.execute(
        select(Page.id, Page.project_id, Page.level_rank, Page.audience_id).where(
            matches_ids(Page.id, page_ids),
            Page.trashed_at.is_(None),
            Page.kind.in_((PageKind.DOC, PageKind.HTML)),
        )
    )
    return {row.id: Parent(row.project_id, row.level_rank, row.audience_id) for row in rows}


async def insert_pages(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    pages: Sequence[Mapping[str, Any]],
    revisions: Sequence[Mapping[str, Any]] = (),
    contributors: Mapping[uuid.UUID, Collection[uuid.UUID]] | None = None,
) -> None:
    """Write documents, each after its parent, with their versions and who wrote in them.

    A page has the columns of ``Page`` it comes with, ``id``, ``parent_id``, ``level_rank`` and
    ``audience_id`` among them, the same for all; a revision those of ``PageRevision`` but the
    level, which is that of its page."""
    if not pages:
        return
    await lock_tree(session, project_id)
    placed = await parents(
        session, {page["parent_id"] for page in pages if page["parent_id"] is not None}
    )
    for page in pages:
        if page["parent_id"] is not None:
            parent = placed.get(page["parent_id"])
            if parent is None or parent.project_id != project_id:
                raise Misplaced("A page is in the project of its parent, and after it")
            if page["level_rank"] < parent.level_rank:
                raise Misplaced("A page cannot be less confidential than its parent")
            if page["audience_id"] is None and parent.audience_id is not None:
                raise Misplaced("A page inside a private page has readers of its own")
        placed[page["id"]] = Parent(project_id, page["level_rank"], page["audience_id"])
    level = {page["id"]: page["level_rank"] for page in pages}
    await session.execute(
        insert(Page),
        [
            {
                "workspace_id": workspace_id,
                "project_id": project_id,
                "kind": PageKind.DOC,
                "updated_level_rank": page["level_rank"] if page.get("updated_by_id") else None,
                **page,
            }
            for page in pages
        ],
    )
    if revisions:
        await session.execute(
            insert(PageRevision),
            [{"level_rank": level[one["page_id"]], **one} for one in revisions],
        )
    wrote = [
        {"page_id": page_id, "user_id": user_id, "level_rank": level[page_id]}
        for page_id, user_ids in (contributors or {}).items()
        for user_id in sorted(user_ids)
    ]
    if wrote:
        await session.execute(insert(PageContributor), wrote)


async def mark_all(session: AsyncSession, project_id: uuid.UUID, page_ids: Any) -> None:
    """Mark the pages of a project among these for the memory: ``pages.mirror`` takes them in
    within minutes, with what points from one to the other. ``page_ids``: ids, or a query."""
    await session.execute(
        update(Page)
        .where(
            Page.project_id == project_id,
            Page.trashed_at.is_(None),
            permissions.active_project(Page.project_id),
            Page.id.in_(page_ids),
        )
        # As old as their text is: the memory dates it by the mark (``mirror``).
        .values(memory_sync_requested_at=func.least(Page.updated_at, func.now()))
        .execution_options(synchronize_session=False)
    )
