import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from io import StringIO

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from psycopg.errors import LockNotAvailable
from sqlalchemy import Connection, Engine, event, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.databases.models import DatabaseRow
from syna.db import Base, engine
from syna.models import include_name

from .conftest import BACKEND_DIR, World, wait_for_waiters
from .database_support import create_database, create_row
from .messaging import create_channel, post
from .migration_support import FORMS_REVISION, historical_downgrade, run_migration
from .test_sharing import allow, page, publish
from .test_whiteboards import create as create_whiteboard

DEPENDENCY_REVISION = "b14988f9832e"
DEPENDENCY_PARENT = "293f75cd8af6"
PUBLIC_SITES = "6ef935ec145b"
REMINDERS_REVISION = "a820fa6e3101"
REMINDERS_PARENT = "73a8da5c18b4"


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini")).get_current_head()
    assert head is not None
    return head


INSERT_SITE = text("""
    INSERT INTO public_sites (
        project_id, slug, title, theme, level_rank, excluded_ids, published_at
    )
    VALUES (:project, :slug, 'Handbook', 'light', 0, '[]', now())
""")
RENAME_SITE = text("UPDATE public_sites SET slug = 'new-handbook' WHERE slug = 'handbook'")


@pytest.mark.parametrize("pending", [False, True], ids=["empty", "pending"])
async def test_reminder_migration_downgrade(world: World, db: AsyncSession, pending: bool) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    if pending:
        channel = await create_channel(world.owner, world.general, "reminders", level_rank=0)
        message = await post(world.owner, channel, "Remember this")
        await db.execute(
            text("""
                INSERT INTO message_reminders (user_id, message_id, due_at)
                VALUES (:user_id, :message_id, now() + interval '1 hour')
                """),
            {"user_id": world.owner.id, "message_id": message["id"]},
        )
        await db.commit()

    try:
        if pending:
            with pytest.raises(DBAPIError, match="Deliver or cancel all pending message reminders"):
                await asyncio.to_thread(command.downgrade, config, REMINDERS_PARENT)
            async with engine.connect() as connection:
                # A refused downgrade rolls back whole: the database stays at its head.
                assert await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                ) == await asyncio.to_thread(head_revision)
                assert await connection.scalar(text("SELECT count(*) FROM message_reminders")) == 1
        else:
            await asyncio.to_thread(command.downgrade, config, REMINDERS_PARENT)
            async with engine.connect() as connection:
                assert (
                    await connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == REMINDERS_PARENT
                )
                assert (
                    await connection.scalar(text("SELECT to_regclass('message_reminders')")) is None
                )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_first_site_migration_reserves_addresses_before_upgrade(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
    try:
        await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
        await db.execute(RENAME_SITE)
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    with pytest.raises(IntegrityError, match="This site address is already in use"):
        await db.execute(INSERT_SITE, {"project": world.other_general, "slug": "handbook"})
    await db.rollback()


async def test_site_migration_upgrades_legacy_first_revision(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
    try:
        # Reproduce the schema originally shipped under this revision ID.
        await db.execute(text("DROP TRIGGER public_site_reserve_slug ON public_sites"))
        await db.execute(text("DROP FUNCTION reserve_public_site_slug()"))
        await db.execute(text("DROP TABLE site_slug_reservations"))
        await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    await db.execute(RENAME_SITE)
    for slug in ("handbook", "new-handbook"):
        with pytest.raises(IntegrityError, match="This site address is already in use"):
            async with db.begin_nested():
                await db.execute(INSERT_SITE, {"project": world.other_general, "slug": slug})
    await db.rollback()


async def test_site_migration_downgrade_preserves_old_addresses(
    world: World, db: AsyncSession
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await db.execute(INSERT_SITE, {"project": world.general, "slug": "handbook"})
    await db.execute(RENAME_SITE)
    await db.commit()
    try:
        await asyncio.to_thread(command.downgrade, config, PUBLIC_SITES)
        reservations = await db.scalars(text("SELECT slug FROM site_slug_reservations"))
        assert set(reservations.all()) == {"handbook", "new-handbook"}
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    with pytest.raises(IntegrityError, match="This site address is already in use"):
        await db.execute(INSERT_SITE, {"project": world.other_general, "slug": "handbook"})
    await db.rollback()


@contextmanager
def _track_dependency_view_attempts() -> Iterator[asyncio.Queue[None]]:
    loop = asyncio.get_running_loop()
    attempts: asyncio.Queue[None] = asyncio.Queue()

    def record_attempt(_connection, _cursor, statement, *_):
        if statement.lstrip().startswith("CREATE OR REPLACE VIEW block_input_dependencies"):
            loop.call_soon_threadsafe(attempts.put_nowait, None)

    event.listen(Engine, "before_cursor_execute", record_attempt)
    try:
        yield attempts
    finally:
        event.remove(Engine, "before_cursor_execute", record_attempt)


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"include_name": include_name})
    return compare_metadata(context, Base.metadata)


async def test_migrations_match_the_models() -> None:
    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
@pytest.mark.parametrize("table_first", [False, True], ids=["view-first", "table-first"])
async def test_dependency_migration_during_living_block_write(
    world: World, db: AsyncSession, downgrade: bool, table_first: bool
) -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    page_id = uuid.UUID((await page(world.owner, world.general))["id"])
    workspace_id = uuid.UUID(world.acme)
    rule = AutomationRule(workspace_id=workspace_id, name="Living block", trigger={}, action={})
    db.add(rule)
    await db.flush()
    input_id = uuid.uuid4()
    db.add(
        AutomationPageBlock(
            workspace_id=workspace_id, rule_id=rule.id, page_id=page_id, input_ids=[input_id]
        )
    )
    await db.commit()

    read_view = text("SELECT input_id FROM block_input_dependencies WHERE page_id = :page_id")
    lock_binding = (
        select(AutomationPageBlock.id)
        .where(AutomationPageBlock.page_id == page_id)
        .with_for_update()
    )
    migrate, target = (
        (command.downgrade, DEPENDENCY_PARENT)
        if downgrade
        else (command.upgrade, DEPENDENCY_REVISION)
    )
    new_input_id = uuid.uuid4()
    try:
        source = DEPENDENCY_REVISION if downgrade else DEPENDENCY_PARENT
        await asyncio.to_thread(historical_downgrade, config, source)

        async with engine.connect() as worker:
            await worker.execute(text("SET LOCAL statement_timeout = '5s'"))
            await worker.execute(text("SET LOCAL deadlock_timeout = '100ms'"))
            if table_first:
                assert await worker.scalar(lock_binding) is not None
            assert await worker.scalar(read_view, {"page_id": page_id}) == input_id

            migration = asyncio.create_task(asyncio.to_thread(migrate, config, target))
            try:
                await wait_for_waiters(1)
                result = await worker.execute(
                    update(AutomationPageBlock)
                    .where(AutomationPageBlock.page_id == page_id)
                    .values(input_ids=[new_input_id])
                )
                assert result.rowcount == 1
                await worker.commit()
            finally:
                await worker.rollback()
                await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == target
            )
            assert await connection.scalar(read_view, {"page_id": page_id}) == new_input_id
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_retries_view_lock_timeout() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, DEPENDENCY_PARENT)

    try:
        async with engine.connect() as reader:
            await reader.execute(text("SELECT 1 FROM block_input_dependencies LIMIT 0"))
            with _track_dependency_view_attempts() as attempts:
                migration = asyncio.create_task(
                    asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
                )
                try:
                    await asyncio.wait_for(attempts.get(), timeout=5)
                    await asyncio.wait_for(attempts.get(), timeout=5)
                finally:
                    await reader.rollback()
                    await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == DEPENDENCY_REVISION
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_attempts_view_lock_once_after_an_earlier_revision() -> None:
    older_revision = "4da178fc5270"
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, older_revision)

    try:
        async with engine.connect() as reader:
            await reader.execute(text("SELECT 1 FROM block_input_dependencies LIMIT 0"))
            with _track_dependency_view_attempts() as attempts:
                migration = asyncio.create_task(
                    asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
                )
                try:
                    with pytest.raises(DBAPIError) as error:
                        await asyncio.wait_for(asyncio.shield(migration), timeout=5)
                    assert isinstance(error.value.orig, LockNotAvailable)
                    assert attempts.qsize() == 1
                finally:
                    await reader.rollback()
                    if not migration.done():
                        await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == older_revision
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_dependency_upgrade_times_out_on_locked_version_stamp() -> None:
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, DEPENDENCY_PARENT)

    try:
        async with engine.connect() as blocker:
            assert (
                await blocker.scalar(text("SELECT version_num FROM alembic_version FOR UPDATE"))
                == DEPENDENCY_PARENT
            )
            migration = asyncio.create_task(
                asyncio.to_thread(command.upgrade, config, DEPENDENCY_REVISION)
            )
            try:
                with pytest.raises(DBAPIError) as error:
                    await asyncio.wait_for(asyncio.shield(migration), timeout=5)
                assert isinstance(error.value.orig, LockNotAvailable)
                assert "UPDATE alembic_version" in (error.value.statement or "")
            finally:
                await blocker.rollback()
                if not migration.done():
                    await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == DEPENDENCY_PARENT
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
def test_dependency_migration_offline_sql_is_atomic(downgrade: bool) -> None:
    source, target = (
        (DEPENDENCY_REVISION, DEPENDENCY_PARENT)
        if downgrade
        else (DEPENDENCY_PARENT, DEPENDENCY_REVISION)
    )
    output = StringIO()
    config = Config(BACKEND_DIR / "alembic.ini", output_buffer=output)
    migrate = command.downgrade if downgrade else command.upgrade
    migrate(config, f"{source}:{target}", sql=True)

    sql = output.getvalue().strip()
    lines = sql.splitlines()
    assert lines.count("BEGIN;") == lines.count("COMMIT;") == 1
    assert sql.startswith("BEGIN;")
    assert sql.endswith("COMMIT;")
    timeout = sql.index("SET LOCAL lock_timeout = '500ms';")
    function = sql.index("CREATE OR REPLACE FUNCTION memory_inputs_of")
    view = sql.index("CREATE OR REPLACE VIEW block_input_dependencies")
    stamp = sql.index(f"UPDATE alembic_version SET version_num='{target}'")
    assert timeout < function < view < stamp
    assert "SAVEPOINT" not in sql
    assert "CREATE INDEX" not in sql
    assert "DROP INDEX" not in sql
    assert sql.count("lock_timeout") == 1


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_tenancy_downgrade_requires_resolving_trash(world: World, kind: str) -> None:
    await allow(world)
    document = await page(world.owner, world.general, "Public handbook", level_rank=0)
    await publish(world.owner, document["id"])
    target = world.general if kind == "project" else world.acme
    path = f"/trash/{kind}/{target}"
    moved = await world.owner.client.post(
        path, json={"name": "General" if kind == "project" else "Acme"}
    )
    assert moved.status_code == 200, moved.text

    script = ScriptDirectory.from_config(Config(BACKEND_DIR / "alembic.ini"))
    revision = script.get_revision("ee6734709538")
    assert revision is not None

    def downgrade(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()

    async with engine.connect() as connection:
        with pytest.raises(DBAPIError, match="Restore or purge all workspace and project trash"):
            await connection.run_sync(downgrade)
        await connection.rollback()

    assert (await world.owner.client.post(f"{path}/restore")).status_code == 204
    async with engine.connect() as connection:
        await connection.run_sync(downgrade)
        await connection.rollback()


async def test_forms_migration_downgrades_without_losing_ordinary_rows(world: World) -> None:
    database = await create_database(world.owner, world.general)
    row = await create_row(world.owner, database, "Ordinary row")
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = "3469ccbc93da"
    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == previous
            )
            assert await connection.scalar(text("SELECT to_regclass('database_forms')")) is None
            assert not await connection.scalar(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = 'database_rows'
                        AND column_name = 'public_form_submission'
                    )
                    """)
            )
            assert (
                await connection.scalar(
                    text("SELECT id::text FROM database_rows WHERE id::text = :id"),
                    {"id": row["id"]},
                )
                == row["id"]
            )
            with pytest.raises(DBAPIError, match="ck_database_views_layout"):
                await connection.execute(text("UPDATE database_views SET layout = 'form'"))
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")


async def test_whiteboard_icon_downgrade_drops_the_column(world: World) -> None:
    board = await create_whiteboard(world.owner, world.general, "Roadmap", icon="🚀")
    config = Config(BACKEND_DIR / "alembic.ini")
    previous = "a820fa6e3101"
    try:
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == previous
            )
            assert not await connection.scalar(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = 'whiteboards'
                        AND column_name = 'icon'
                    )
                    """)
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, "head")

    restored = await world.owner.client.get(f"/whiteboards/{board['id']}")
    assert restored.status_code == 200, restored.text
    assert (restored.json()["title"], restored.json()["icon"]) == ("Roadmap", None)


@pytest.mark.parametrize("retained", ["form view", "public submission provenance"])
async def test_forms_migration_refuses_to_drop_feature_data(
    world: World, db: AsyncSession, retained: str
) -> None:
    database = await create_database(world.owner, world.general)
    if retained == "form view":
        view = await world.owner.client.post(
            f"/databases/{database['id']}/views", json={"name": "Intake", "layout": "form"}
        )
        assert view.status_code == 201, view.text
    else:
        row = await create_row(world.owner, database)
        await db.execute(
            update(DatabaseRow)
            .where(DatabaseRow.id == uuid.UUID(row["id"]))
            .values(public_form_submission=True)
        )
        await db.commit()

    with pytest.raises(DBAPIError, match=f"Cannot downgrade database forms while {retained}"):
        await run_migration(FORMS_REVISION, downgrade=True)
    assert await db.scalar(text("SELECT to_regclass('database_forms')")) == "database_forms"
