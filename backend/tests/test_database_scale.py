"""What large databases rest on: rows that know their database, one count for all the pages
of a query, and an access read once for the statement."""

import base64
import json
import threading
import uuid
from typing import Any

import psycopg
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.databases.models import DatabaseRow
from syna.db import engine
from syna.extensions import registry
from syna.memory.content import UNKNOWN_WRITER
from syna.memory.models import MemoryItem
from syna.pages import mirror
from syna.pages import service as pages
from syna.pages.models import Page

from .conftest import Actor, Api, World
from .database_support import (
    add_property,
    create_database,
    create_row,
    option_id,
    run_query,
    titles,
)
from .migration_support import load_migration, run_migration
from .test_sharing import page

ROWS_KNOW_THEIR_DATABASE = "d3b8f60a5e17"


async def test_a_row_knows_its_database_and_follows_its_page(
    world: World, db: AsyncSession
) -> None:
    first = await create_database(world.editor, world.general, "First")
    second = await create_database(world.editor, world.general, "Second")
    row = await create_row(world.editor, first, "Row")
    row_id = uuid.UUID(row["id"])

    async def stored() -> tuple:
        columns = (DatabaseRow.database_id, DatabaseRow.change_seq)
        found = await db.execute(select(*columns).where(DatabaseRow.id == row_id))
        return tuple(found.one())

    database_id, stamp = await stored()
    assert str(database_id) == first["id"]

    await db.execute(
        update(Page).where(Page.id == row_id).values(parent_id=uuid.UUID(second["id"]))
    )
    await db.commit()

    # Its undo stamp is that of its own last change.
    assert await stored() == (uuid.UUID(second["id"]), stamp)
    assert await titles(world.editor, first) == []
    assert await titles(world.editor, second) == ["Row"]


async def test_a_row_made_as_a_page_is_listed_last(world: World) -> None:
    database = await create_database(world.editor, world.general, "Loose")
    await page(world.editor, world.general, "Loose", kind="row", parent_id=database["id"])
    await create_row(world.editor, database, "Placed")

    result = await run_query(world.editor, database, limit=1)
    assert [row["title"] for row in result["rows"]] == ["Placed"]
    assert result["total"] == 2
    after = await run_query(world.editor, database, limit=1, cursor=result["next_cursor"])
    assert [row["title"] for row in after["rows"]] == ["Loose"]
    assert after["next_cursor"] is None


async def test_the_migration_fills_the_rows_already_there(world: World, db: AsyncSession) -> None:
    database = await create_database(world.editor, world.general, "Before")
    await create_row(world.editor, database, "One")
    await run_migration(ROWS_KNOW_THEIR_DATABASE, downgrade=True)
    try:
        # A row page without values, as older versions left it.
        await db.execute(text("DELETE FROM database_rows"))
        await db.commit()
    finally:
        await run_migration(ROWS_KNOW_THEIR_DATABASE)
    assert set(await db.scalars(select(DatabaseRow.database_id))) == {uuid.UUID(database["id"])}
    assert await titles(world.editor, database) == ["One"]


@pytest.mark.parametrize("stored", [True, False])
async def test_the_migration_keeps_a_move_made_while_it_fills(
    world: World, db: AsyncSession, stored: bool
) -> None:
    first = await create_database(world.editor, world.general, "First")
    second = await create_database(world.editor, world.general, "Second")
    row_id = uuid.UUID((await create_row(world.editor, first, "Row"))["id"])
    # As the migration finds it: without its database, or without values at all.
    await db.execute(
        text(
            "UPDATE database_rows SET database_id = NULL" if stored else "DELETE FROM database_rows"
        )
    )
    await db.commit()
    module = load_migration(ROWS_KNOW_THEIR_DATABASE)

    moves = []

    def move(_connection, _cursor, statement: str, *_: object) -> None:
        # Another session moves the row right before the migration writes it, and saves later.
        if moves or ("UPDATE" if stored else "INSERT INTO") + " database_rows" not in statement:
            return
        mover = psycopg.connect(engine.url.set(drivername="postgresql").render_as_string(False))
        mover.execute("UPDATE pages SET parent_id = %s WHERE id = %s", (second["id"], row_id))
        moves.append(threading.Timer(0.5, lambda: (mover.commit(), mover.close())))
        moves[0].start()

    def fill(connection: Connection) -> None:
        event.listen(connection, "before_cursor_execute", move)
        context = MigrationContext.configure(connection)
        with Operations.context(context), context.begin_transaction(), context.autocommit_block():
            module._fill()

    async with engine.connect() as connection:
        await connection.run_sync(fill)
    moves[0].join()
    kept = await db.scalar(select(DatabaseRow.database_id).where(DatabaseRow.id == row_id))
    assert str(kept) == second["id"]


async def test_only_the_first_page_counts(world: World) -> None:
    database = await create_database(world.editor, world.general, "Pages")
    stage = await add_property(
        world.editor, database, "Stage", "select", options=[{"name": "A"}, {"name": "B"}]
    )
    a, b = option_id(stage, "A"), option_id(stage, "B")
    for index in range(5):
        await create_row(world.editor, database, f"R{index}", values={stage["id"]: a})
    await create_row(world.editor, database, "Other", values={stage["id"]: b})

    first = await run_query(world.editor, database, group_by=stage["id"], limit=2)
    assert {group["key"]: group["count"] for group in first["groups"]} == {None: 0, a: 5, b: 1}
    second = await run_query(
        world.editor, database, group_by=stage["id"], limit=2, cursor=first["next_cursor"]
    )
    assert (second["total"], second["groups"]) == (6, None)

    column = await run_query(world.editor, database, group_by=stage["id"], group={"key": a})
    assert (column["total"], len(column["rows"])) == (5, 5)
    # A key no option has any more.
    gone = await run_query(world.editor, database, group_by=stage["id"], group={"key": "gone"})
    assert (gone["total"], gone["rows"]) == (0, [])


async def test_a_cursor_gives_its_total_only_to_its_query_and_reader(world: World) -> None:
    database = await create_database(world.owner, world.general, "Pages", level_rank=0)
    stage = await add_property(world.owner, database, "Stage", "select", options=[{"name": "A"}])
    a = option_id(stage, "A")
    for index in range(4):
        values = {stage["id"]: a} if index < 3 else {}
        level = 0 if index < 2 else 10
        await create_row(world.owner, database, f"R{index}", values=values, level_rank=level)
    first = await run_query(world.owner, database, group_by=stage["id"], limit=1)
    cursor = first["next_cursor"]

    async def total(actor: Actor, cursor: str, **body: Any) -> int:
        return (await run_query(actor, database, limit=1, cursor=cursor, **body))["total"]

    assert await total(world.owner, cursor, group_by=stage["id"]) == 4
    assert await total(world.owner, cursor, group_by=stage["id"], group={"key": a}) == 3
    assert await total(world.owner, cursor, search="R1") == 1
    assert await total(world.viewer, cursor, group_by=stage["id"]) == 2
    # Nor is a total of the caller's own making taken.
    parts = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    parts[-1][1][0] = 99
    made = base64.urlsafe_b64encode(json.dumps(parts).encode()).decode()
    assert await total(world.owner, made, group_by=stage["id"]) == 4


async def test_a_cursor_from_the_version_before_goes_on(world: World) -> None:
    database = await create_database(world.editor, world.general, "Pages")
    size = await add_property(world.editor, database, "Size", "number")
    for title, value in (("One", 1), ("Two", 2), ("Empty", None)):
        await create_row(world.editor, database, title, values={size["id"]: value})
    loose = {"kind": "row", "parent_id": database["id"]}
    for title in ("Loose", "Last"):
        await page(world.editor, world.general, title, **loose)
    sorts = [{"property": size["id"], "direction": "ascending"}]
    first = await run_query(world.editor, database, sorts=sorts)
    assert [row["title"] for row in first["rows"]] == ["One", "Two", "Empty", "Loose", "Last"]

    for index, (row, value) in enumerate(zip(first["rows"], (1.0, 2.0, None, None), strict=False)):
        # Whether each part is empty came before it, and a row without a place had none.
        position = ["f", float(index + 1)] if index < 3 else ["n", None]
        parts = [
            *(["b", value is None], ["n", None] if value is None else ["f", value]),
            *(["b", index == 3], position),
            *(["b", False], ["t", row["created_at"]], ["u", row["id"]]),
        ]
        cursor = base64.urlsafe_b64encode(json.dumps(parts).encode()).decode().rstrip("=")
        after = await run_query(world.editor, database, sorts=sorts, cursor=cursor)
        assert [r["title"] for r in after["rows"]] == [
            r["title"] for r in first["rows"][index + 1 :]
        ]
        assert after["total"] == 5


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


async def test_the_pages_of_a_large_branch_are_one_parameter(
    world: World, db: AsyncSession
) -> None:
    database = await create_database(world.owner, world.general, "Deals")
    page = await db.get_one(Page, uuid.UUID(database["id"]))
    many = [uuid.uuid4() for _ in range(70_000)]
    assert await pages._has_outside_children(db, many, []) is False
    await pages._detach_outside(db, page, many, [])
    assert list(await db.scalars(pages._cover_images(many))) == []
    await mirror._mirror_pages(db, many, UNKNOWN_WRITER)


@pytest.mark.parametrize(
    "action", ["page.trash", "page.restore", "page.change_level", "page.change_privacy"]
)
async def test_a_change_of_many_pages_is_followed(
    world: World, db: AsyncSession, action: str
) -> None:
    database = await create_database(world.owner, world.general, "Deals")
    page = await db.get_one(Page, uuid.UUID(database["id"]))
    await events.emit(
        db,
        action,
        workspace_id=page.workspace_id,
        target_type="page",
        target_id=page.id,
        metadata={
            "page.change_level": {"from": 20, "to": 10},
            "page.change_privacy": {"private": True},
        }.get(action, {}),
        payload={"page_ids": [page.id, *(uuid.uuid4() for _ in range(70_000))]},
    )


async def test_many_rows_restored_together_return_to_the_memory_shortly(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mirror, "MIRRORED_AT_ONCE", 1)
    database = await create_database(world.owner, world.general, "Deals")
    ids = [database["id"], (await create_row(world.owner, database, "Acme"))["id"]]
    mirrored = select(MemoryItem.external_id).where(
        MemoryItem.external_id.in_(ids), MemoryItem.trashed_at.is_(None)
    )
    assert set(await db.scalars(mirrored)) == set(ids)

    assert (await world.owner.client.delete(f"/pages/{database['id']}")).status_code == 204
    assert set(await db.scalars(mirrored)) == set()
    credential, _ = await api.token(world.editor, name="Restorer")
    restored = await credential.post(f"/pages/{database['id']}/restore")
    assert restored.is_success, restored.text
    assert set(await db.scalars(mirrored)) == set()

    while await mirror.backfill(db):
        await db.commit()
    assert set(await db.scalars(mirrored)) == set(ids)
    # Whoever restored them is who brought them back, as when they are few.
    changed = select(MemoryItem.updated_by_user_id, MemoryItem.updated_by_is_agent).where(
        MemoryItem.external_id.in_(ids)
    )
    assert set((await db.execute(changed)).tuples()) == {(world.editor.id, True)}
    assert set(await db.scalars(select(Page.memory_sync_writer))) == {None}
