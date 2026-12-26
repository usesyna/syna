"""What a legal hold keeps of the content that leaves together with its source.

An answer, a paragraph or a drawing written from something that closes or goes to the trash
leaves the places it was written in at once, held or not: who may not read the source any more
must not read it there. On hold its rows are copied first, for whoever runs the instance; the
copies go in the first night after the hold.
"""

import uuid

from sqlalchemy import ColumnElement, delete, func, insert, literal, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import Base
from syna.retention.models import HeldCopy
from syna.workspaces import hold


async def keep(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *rows: tuple[type[Base], ColumnElement[bool]],
) -> None:
    """Copy these rows, each a table and which of its rows, if the workspace is on hold.
    Before they change."""
    if not await hold.is_held(session, workspace_id):
        return
    await session.flush()
    for model, which in rows:
        name = model.__tablename__
        await session.execute(
            insert(HeldCopy).from_select(
                ["workspace_id", "table_name", "row_id", "content"],
                select(
                    literal(workspace_id),
                    literal(name),
                    model.id,
                    func.to_jsonb(literal_column(name)),
                ).where(which),
            )
        )


async def forget(session: AsyncSession) -> None:
    """Delete the copies of the workspaces whose hold ended."""
    over = list(
        await session.scalars(
            select(HeldCopy.workspace_id).where(hold.not_held(HeldCopy.workspace_id)).distinct()
        )
    )
    if not over:
        return
    # A hold may come back meanwhile: it is asked for again once it cannot change any more.
    await hold.wait_for_changes(session, over)
    await session.execute(
        delete(HeldCopy).where(
            HeldCopy.workspace_id.in_(over), hold.not_held(HeldCopy.workspace_id)
        )
    )
