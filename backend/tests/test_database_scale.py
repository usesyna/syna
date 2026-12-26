"""What large databases rest on: rows that know their database, one count for all the pages
of a query, and an access read once for the statement."""

import uuid

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.extensions import registry
from syna.pages import mirror
from syna.pages.models import Page

from .conftest import World
from .database_support import create_database, create_row, run_query, titles


@pytest.mark.parametrize("policies", [False, True])
async def test_the_access_read_once_is_the_access_of_every_row(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, policies: bool
) -> None:
    if policies:
        monkeypatch.setattr(registry, "scope_policies", [lambda target: target.level_rank < 100])
    database = await create_database(world.owner, world.general, "Levels")
    await create_row(world.owner, database, "Open")
    raised = await create_row(world.owner, database, "Raised")
    await db.execute(update(Page).where(Page.id == uuid.UUID(raised["id"])).values(level_rank=20))
    await db.commit()

    assert await titles(world.owner, database) == ["Open", "Raised"]
    assert await titles(world.editor, database) == ["Open"]
    assert (await run_query(world.editor, database))["total"] == 1
    # The same answer row by row.
    scope = permissions.access_scope_cte(world.editor.principal)
    visible = permissions.content_visible(
        world.editor.principal, scope, Page.project_id, Page.level_rank
    )
    joined = select(Page.title).join(scope, visible)
    joined = joined.where(Page.parent_id == uuid.UUID(database["id"]))
    assert list(await db.scalars(joined)) == ["Open"]


async def test_more_rows_than_a_statement_takes_parameters(db: AsyncSession) -> None:
    await mirror.mark_for_sync(db, [uuid.uuid4() for _ in range(70_000)])
