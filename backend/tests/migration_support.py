"""Running the upgrade of one data migration against the test database."""

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection

from syna.db import engine

VERSIONS = Path(__file__).parent.parent / "migrations" / "versions"


async def run_migration(revision: str, *, downgrade: bool = False) -> None:
    """Run one revision directly on the data the test has written."""
    [path] = VERSIONS.glob(f"*_{revision}_*.py")
    spec = importlib.util.spec_from_file_location(f"migration_{revision}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def migrate(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            if downgrade:
                module.downgrade()
            else:
                module.upgrade()

    async with engine.begin() as connection:
        await connection.run_sync(migrate)
