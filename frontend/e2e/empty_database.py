"""Empties the database of the end-to-end suite, as e2e/stack.py leaves it after the migrations.

playwright.config.ts runs it when a test worker starts: Playwright starts one at the
beginning of a run and a new one after every failure, so the retry of a spec starts
where its first attempt started instead of meeting the workspaces, people and instance
settings the failed attempt left behind. The servers keep running; the job queue's own
tables are kept, since the worker of the stack holds rows in them.

    uv run --directory ../backend python ../frontend/e2e/empty_database.py

The database is ``SYNA_E2E_DATABASE`` (default ``syna_e2e``) on the server of
``SYNA_DATABASE_URL``.
"""

import os
import time

import psycopg
from psycopg import sql
from sqlalchemy import make_url

from syna.config import Settings

DATABASE = os.environ.get("SYNA_E2E_DATABASE", "syna_e2e")
ATTEMPTS = 30


def main() -> None:
    server = make_url(Settings().database_url).set(drivername="postgresql", database=DATABASE)
    with psycopg.connect(server.render_as_string(hide_password=False), autocommit=True) as db:
        tables = [
            sql.Identifier(schema, name)
            for schema, name in db.execute(
                "SELECT schemaname, tablename FROM pg_tables"
                " WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
                " AND tablename <> 'alembic_version' AND tablename NOT LIKE 'procrastinate%'"
            )
        ]
        # Waiting for a table also stops whoever asks for it next. A job that reads it on one
        # connection and asks for it again on another would then never end: short waits.
        db.execute("SET lock_timeout = '2s'")
        # Without the triggers that keep the audit log append-only (the suite's own server).
        db.execute("SET session_replication_role = replica")
        truncate = sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(", ").join(tables)
        )
        # The worker of the stack may still be running jobs of the failed attempt (the
        # memory mirror of thousands of rows): locking every table one after the other
        # can then deadlock with one of them, which PostgreSQL resolves by cancelling
        # one side, or wait on each other until the timeout. Trying again once that job moved
        # on empties the database all the same.
        for attempt in range(ATTEMPTS):
            try:
                db.execute(truncate)
                return
            except (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable):
                if attempt == ATTEMPTS - 1:
                    raise
                time.sleep(0.5)


if __name__ == "__main__":
    main()
