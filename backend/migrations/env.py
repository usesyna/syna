import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.migration import MigrationContext
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from syna import models  # registers the tables on Base.metadata
from syna.config import get_settings
from syna.db import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    # `syna restore` migrates the database it restored, passed by the caller.
    return config.attributes.get("database_url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        include_name=models.include_name,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _mark_revision_applied(ctx: MigrationContext, **kwargs: object) -> None:
    # Online revisions share one transaction, and earlier revisions may still hold locks.
    ctx.opts["revision_applied"] = True


def do_run_migrations(connection: Connection) -> None:
    # An upgrade is one transaction, so that a revision that fails undoes them all. On an
    # empty database there is nothing to undo, and all the revisions together would hold more
    # locks than PostgreSQL has room for with its default settings.
    empty = MigrationContext.configure(connection).get_current_revision() is None
    connection.rollback()
    context.configure(
        connection=connection,
        transaction_per_migration=empty,
        target_metadata=target_metadata,
        include_name=models.include_name,
        on_version_apply=_mark_revision_applied,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_database_url(), poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
