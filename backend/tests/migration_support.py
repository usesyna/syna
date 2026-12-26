"""Run data migrations and historical downgrades in the test database."""

import importlib.util
from pathlib import Path
from types import ModuleType

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection

from syna.db import engine

FORMS_REVISION = "f103af360001"
UNDO_CHANGE_SEQUENCES = "42fd4fd1e4cc"
VERSIONS = Path(__file__).parent.parent / "migrations" / "versions"


def load_migration(revision: str) -> ModuleType:
    [path] = VERSIONS.glob(f"*_{revision}_*.py")
    spec = importlib.util.spec_from_file_location(f"migration_{revision}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run_migration(revision: str, *, downgrade: bool = False) -> None:
    """Run one revision directly on the data the test has written."""
    module = load_migration(revision)

    def migrate(connection: Connection) -> None:
        # In a transaction of the migration context, as alembic runs it: a revision may
        # commit it to run statements outside of any (``autocommit_block``).
        context = MigrationContext.configure(connection)
        with Operations.context(context), context.begin_transaction():
            if downgrade:
                module.downgrade()
            else:
                module.upgrade()

    async with engine.connect() as connection:
        await connection.run_sync(migrate)


def historical_downgrade(config: Config, revision: str) -> None:
    command.downgrade(config, revision)
