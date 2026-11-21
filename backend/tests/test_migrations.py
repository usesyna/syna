import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from syna.db import Base, engine
from syna.models import include_name

from .conftest import BACKEND_DIR, World
from .test_sharing import allow, page, publish


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"include_name": include_name})
    return compare_metadata(context, Base.metadata)


async def test_migrations_match_the_models() -> None:
    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []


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
