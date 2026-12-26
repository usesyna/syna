r"""The upgrade of a database that holds the data of a company.

A migration that passes on an empty database can still fail on rows. Each file of
``tests/data`` holds the rows of the sample company as the application wrote them at an
older revision, the one in its name: the schema of that revision is built, the rows are
put in, and the database is upgraded to head.

To add a file, for instance at a release, with a throwaway database at that release:

    alembic upgrade head && syna demo seed
    syna worker    # until its queue is empty
    psql -c "UPDATE users SET password_hash = 'none' WHERE password_hash IS NOT NULL" \
         -c "UPDATE personal_access_tokens SET token_hash = md5(id::text)"
    pg_dump --data-only --inserts --rows-per-insert=200 \
        --exclude-table-data=alembic_version --exclude-table-data='procrastinate_*' \
        | grep -v '^\\' | gzip -9n > tests/data/company_REVISION.sql.gz
"""

import asyncio
import gzip
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from syna.db import Base, engine

from .conftest import BACKEND_DIR, TEST_DATABASE_URL, rebuild_schema

SNAPSHOTS = sorted((Path(__file__).parent / "data").glob("company_*.sql.gz"))
# What people wrote: an upgrade neither loses nor adds any of it.
MAIN_TABLES = (
    "users",
    "workspaces",
    "workspace_members",
    "projects",
    "pages",
    "page_revisions",
    "databases",
    "database_rows",
    "database_views",
    "whiteboards",
    "memory_items",
    "conversations",
    "conversation_members",
    "messages",
    "message_reactions",
    "comment_threads",
    "comments",
    "attachments",
    "automation_rules",
    "connections",
    "ask_turns",
    "audit_events",
)


def put_rows_in(snapshot: Path) -> None:
    dsn = TEST_DATABASE_URL.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn) as conn:
        # Rows go in as they were: no trigger, and foreign keys in any order.
        conn.execute("SET session_replication_role = replica")
        tables = conn.execute(
            "SELECT string_agg(format('%I', tablename), ', ') FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        ).fetchone()[0]
        # The rows the migrations themselves add are in the snapshot too.
        conn.execute(f"TRUNCATE {tables}")
        conn.execute(gzip.decompress(snapshot.read_bytes()))


async def count_rows(conn: AsyncConnection) -> dict[str, int]:
    return {
        table: await conn.scalar(text(f"SELECT count(*) FROM {table}")) for table in MAIN_TABLES
    }


@pytest.mark.parametrize("snapshot", SNAPSHOTS, ids=lambda path: path.name.split(".")[0])
async def test_the_data_of_a_company_survives_the_upgrade(snapshot: Path) -> None:
    revision = snapshot.name.removeprefix("company_").removesuffix(".sql.gz")
    await engine.dispose()
    try:
        await asyncio.to_thread(rebuild_schema, revision)
        await asyncio.to_thread(put_rows_in, snapshot)
        async with engine.connect() as conn:
            before = await count_rows(conn)
        assert all(before.values()), before
        await engine.dispose()

        await asyncio.to_thread(command.upgrade, Config(BACKEND_DIR / "alembic.ini"), "head")
    except BaseException:
        # The next tests need the current schema.
        await engine.dispose()
        await asyncio.to_thread(rebuild_schema)
        raise
    async with engine.connect() as conn:
        assert await count_rows(conn) == before
        # Every row reads as the application reads it, enums and JSON included.
        for table in Base.metadata.sorted_tables:
            rows = (await conn.execute(select(table))).all()
            assert len(rows) == await conn.scalar(select(func.count()).select_from(table))
