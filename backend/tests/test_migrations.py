import asyncio
import uuid
from io import StringIO

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationPageBlock, AutomationRule
from syna.db import Base, engine
from syna.models import include_name

from .conftest import BACKEND_DIR, World, wait_for_waiters
from .test_sharing import allow, page, publish


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"include_name": include_name})
    return compare_metadata(context, Base.metadata)


async def test_migrations_match_the_models() -> None:
    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
async def test_dependency_migration_during_living_block_write(
    world: World, db: AsyncSession, downgrade: bool
) -> None:
    revision, parent = "b14988f9832e", "293f75cd8af6"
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
    migrate, target = (command.downgrade, parent) if downgrade else (command.upgrade, revision)
    try:
        if not downgrade:
            await asyncio.to_thread(command.downgrade, config, parent)

        async with engine.connect() as worker:
            await worker.execute(text("SET LOCAL statement_timeout = '5s'"))
            # Exercise the two lock orders used by workers on either side of the migration.
            if downgrade:
                assert await worker.scalar(lock_binding) is not None
            else:
                assert await worker.scalar(read_view, {"page_id": page_id}) == input_id

            migration = asyncio.create_task(asyncio.to_thread(migrate, config, target))
            try:
                await wait_for_waiters(1)
                if downgrade:
                    assert await worker.scalar(read_view, {"page_id": page_id}) == input_id
                result = await worker.execute(
                    update(AutomationPageBlock)
                    .where(AutomationPageBlock.page_id == page_id)
                    .values(input_ids=[uuid.uuid4()])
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
            index_valid = await connection.scalar(
                text("""
                SELECT indisvalid FROM pg_index
                WHERE indexrelid = to_regclass('ix_automation_page_blocks_page_id_text')
            """)
            )
            assert index_valid is (None if downgrade else True)
    finally:
        await asyncio.to_thread(command.upgrade, config, revision)


async def test_dependency_upgrade_retries_view_lock_timeout() -> None:
    revision, parent = "b14988f9832e", "293f75cd8af6"
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(command.downgrade, config, parent)

    try:
        async with engine.connect() as reader:
            await reader.execute(text("SELECT 1 FROM block_input_dependencies LIMIT 0"))
            migration = asyncio.create_task(asyncio.to_thread(command.upgrade, config, revision))
            try:
                await wait_for_waiters(1)
                await asyncio.sleep(3)
            finally:
                await reader.rollback()
                await migration

        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == revision
            )
    finally:
        await asyncio.to_thread(command.upgrade, config, revision)


@pytest.mark.parametrize("downgrade", [False, True], ids=["upgrade", "downgrade"])
def test_dependency_migration_offline_sql_is_atomic(downgrade: bool) -> None:
    revision, parent = "b14988f9832e", "293f75cd8af6"
    source, target = (revision, parent) if downgrade else (parent, revision)
    output = StringIO()
    config = Config(BACKEND_DIR / "alembic.ini", output_buffer=output)
    migrate = command.downgrade if downgrade else command.upgrade
    migrate(config, f"{source}:{target}", sql=True)

    sql = output.getvalue().strip()
    lines = sql.splitlines()
    assert lines.count("BEGIN;") == lines.count("COMMIT;") == 1
    assert sql.startswith("BEGIN;")
    assert sql.endswith("COMMIT;")
    index_command = "DROP INDEX IF EXISTS" if downgrade else "CREATE INDEX IF NOT EXISTS"
    index = sql.index(f"{index_command} ix_automation_page_blocks_page_id_text")
    function = sql.index("CREATE OR REPLACE FUNCTION memory_inputs_of")
    view = sql.index("CREATE OR REPLACE VIEW block_input_dependencies")
    stamp = sql.index(f"UPDATE alembic_version SET version_num='{target}'")
    assert index < function < view < stamp
    assert "SAVEPOINT" not in sql
    assert "lock_timeout" not in sql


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
