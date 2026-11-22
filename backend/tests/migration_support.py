"""Run data migrations and historical downgrades in the test database."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

from alembic import command, op
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection

from syna.db import engine

from .conftest import TEST_DATABASE_URL

FORMS_REVISION = "f103af360001"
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


def _remove_empty_forms_schema() -> None:
    connection = op.get_bind()
    assert connection.exec_driver_sql("SELECT current_database()").scalar_one() == (
        TEST_DATABASE_URL.database
    )
    assert not connection.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM database_forms)").scalar()
    assert not connection.exec_driver_sql(
        "SELECT EXISTS (SELECT 1 FROM database_rows WHERE public_form_submission)"
    ).scalar()
    op.execute("ALTER TABLE database_rows DROP COLUMN public_form_submission")
    op.execute("DROP TABLE database_forms")
    op.execute("ALTER TABLE database_views DROP CONSTRAINT ck_database_views_layout")
    op.execute("""
        ALTER TABLE database_views ADD CONSTRAINT ck_database_views_layout
        CHECK (layout IN ('table', 'board', 'list', 'calendar', 'gallery', 'timeline', 'chart'))
        """)


def historical_downgrade(config: Config, revision: str) -> None:
    """Undo the empty test schema in the same transaction as a historical downgrade."""
    script = ScriptDirectory.from_config(config)
    forms = script.get_revision(FORMS_REVISION)
    assert forms is not None
    forms.module.downgrade = _remove_empty_forms_schema
    with patch.object(ScriptDirectory, "from_config", return_value=script):
        command.downgrade(config, revision)
