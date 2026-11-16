from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection

from syna.db import Base, engine
from syna.models import include_name


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"include_name": include_name})
    return compare_metadata(context, Base.metadata)


async def test_migrations_match_the_models() -> None:
    async with engine.connect() as connection:
        assert await connection.run_sync(_diff) == []
