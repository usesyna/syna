"""Internal change sequences of a tree, including objects below the actor's clearance."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.change_history import revisions
from syna.databases.models import (
    Database,
    DatabaseForm,
    DatabaseRow,
    DatabaseTemplate,
    DatabaseView,
)
from syna.pages.models import Page
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard, WhiteboardImage


def _branch(root_ids: Collection[uuid.UUID]):
    tree = select(Page.id).where(Page.id.in_(root_ids)).cte("history_branch", recursive=True)
    return tree.union_all(select(Page.id).join(tree, Page.parent_id == tree.c.id))


async def lock_schemas(
    session: AsyncSession,
    root_ids: Collection[uuid.UUID],
    *,
    containing: Collection[uuid.UUID] = (),
) -> None:
    """Exclude schema writes and cross-project writes to the paired rows of a branch."""
    tree = select(_branch(root_ids).c.id)
    await session.execute(
        select(Database.id)
        .where(Database.id.in_(tree) | Database.id.in_(containing))
        .order_by(Database.id)
        .with_for_update()
    )


def subtree(root_id: uuid.UUID) -> tuple[Select, ...]:
    ids = select(_branch([root_id]).c.id)
    boards = select(Whiteboard.id).where(Whiteboard.parent_page_id.in_(ids))
    covers = select(Page.cover_attachment_id).where(Page.id.in_(ids))
    return (
        revisions(Page, Page.id.in_(ids)),
        revisions(DatabaseRow, DatabaseRow.id.in_(ids)),
        *database_objects(ids),
        *whiteboard_objects(boards),
        revisions(Attachment, Attachment.id.in_(covers)),
    )


def database_objects(ids: Select) -> tuple[Select, ...]:
    views = select(DatabaseView.id).where(DatabaseView.database_id.in_(ids))
    return (
        revisions(Database, Database.id.in_(ids)),
        revisions(DatabaseView, DatabaseView.id.in_(views)),
        revisions(DatabaseForm, DatabaseForm.id.in_(views)),
        revisions(DatabaseTemplate, DatabaseTemplate.database_id.in_(ids)),
    )


def whiteboard_objects(ids: Select) -> tuple[Select, ...]:
    images = select(WhiteboardImage.attachment_id).where(WhiteboardImage.whiteboard_id.in_(ids))
    return (
        revisions(Whiteboard, Whiteboard.id.in_(ids)),
        revisions(WhiteboardImage, WhiteboardImage.whiteboard_id.in_(ids)),
        revisions(Attachment, Attachment.id.in_(images)),
    )
