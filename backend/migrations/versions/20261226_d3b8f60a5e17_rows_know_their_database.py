"""Rows know their database, so that a large one opens in its own order from an index.

``database_rows.database_id`` repeats the parent of the row's page. Triggers keep it: a row
takes it when stored and follows its page to another database, and every page of kind ``row``
has its values row by the end of the transaction that creates it. The rows are filled in
committed batches and the indexes built concurrently, so reads and writes go on meanwhile;
every step can run again after a failure.

``pages.memory_sync_writer`` keeps who restored many pages at once until the memory has them
back.

Revision ID: d3b8f60a5e17
Revises: d4b17e90c3a5
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3b8f60a5e17"
down_revision: str | Sequence[str] | None = "d4b17e90c3a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROWS_PER_BATCH = 5000

_TRIGGERS = """
    CREATE OR REPLACE FUNCTION set_row_database() RETURNS trigger AS $$
        BEGIN
            NEW.database_id := (SELECT parent_id FROM pages WHERE id = NEW.id);
            RETURN NEW;
        END
    $$ LANGUAGE plpgsql;

    CREATE OR REPLACE FUNCTION follow_row_database() RETURNS trigger AS $$
        DECLARE
            quiet text := current_setting('syna.renumbering_database_rows', true);
        BEGIN
            -- Not a change of the row of its own: its undo stamp stays as it is.
            PERFORM set_config('syna.renumbering_database_rows', 'on', true);
            UPDATE database_rows SET database_id = NEW.parent_id WHERE id = NEW.id;
            PERFORM set_config('syna.renumbering_database_rows', coalesce(quiet, ''), true);
            RETURN NULL;
        END
    $$ LANGUAGE plpgsql;

    CREATE OR REPLACE FUNCTION ensure_row_values() RETURNS trigger AS $$
        BEGIN
            INSERT INTO database_rows (id) SELECT id FROM pages WHERE id = NEW.id
            ON CONFLICT DO NOTHING;
            RETURN NULL;
        END
    $$ LANGUAGE plpgsql;

    CREATE OR REPLACE TRIGGER set_row_database BEFORE INSERT ON database_rows
    FOR EACH ROW EXECUTE FUNCTION set_row_database();

    CREATE OR REPLACE TRIGGER follow_row_database AFTER UPDATE OF parent_id ON pages
    FOR EACH ROW WHEN (NEW.kind = 'row' AND OLD.parent_id IS DISTINCT FROM NEW.parent_id)
    EXECUTE FUNCTION follow_row_database();

    DROP TRIGGER IF EXISTS ensure_row_values ON pages;
    CREATE CONSTRAINT TRIGGER ensure_row_values AFTER INSERT ON pages
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind = 'row')
    EXECUTE FUNCTION ensure_row_values();
"""


_FILL_BATCH = """
    DO $$ BEGIN
        PERFORM FROM database_rows WHERE id > '{after}' AND id <= '{last}'
        ORDER BY id FOR NO KEY UPDATE;
        UPDATE database_rows SET database_id = pages.parent_id FROM pages
        WHERE pages.id = database_rows.id
        AND database_rows.id > '{after}' AND database_rows.id <= '{last}'
        AND database_rows.database_id IS DISTINCT FROM pages.parent_id;
    END $$
"""


def _fill() -> None:
    """Give every row its database, a batch of rows in id order at a time."""
    connection = op.get_bind()
    # Not a change of the rows: their undo stamps stay as they are.
    connection.execute(sa.text("SET syna.renumbering_database_rows = 'on'"))
    after = str(uuid.UUID(int=0))
    while ids := (
        connection.execute(
            sa.text("SELECT id FROM pages WHERE kind = 'row' AND id > :after ORDER BY id LIMIT :n"),
            {"after": after, "n": _ROWS_PER_BATCH},
        )
        .scalars()
        .all()
    ):
        span = {"after": after, "last": str(ids[-1])}
        # A page without values waits for whoever is moving it: its move finds no values to
        # follow it.
        connection.execute(
            sa.text(
                "INSERT INTO database_rows (id) SELECT id FROM pages "
                "WHERE kind = 'row' AND id > :after AND id <= :last "
                "AND NOT EXISTS (SELECT FROM database_rows WHERE database_rows.id = pages.id) "
                "ORDER BY id FOR SHARE ON CONFLICT DO NOTHING"
            ),
            span,
        )
        # Values locked first, then the parent read by a statement of its own: a move already
        # saved is seen, and one still going on writes after this.
        connection.exec_driver_sql(_FILL_BATCH.format(**span))
        after = span["last"]
    connection.execute(sa.text("RESET syna.renumbering_database_rows"))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("ALTER TABLE database_rows ADD COLUMN IF NOT EXISTS database_id UUID")
    op.execute("ALTER TABLE pages ADD COLUMN IF NOT EXISTS memory_sync_writer JSONB")
    op.execute(_TRIGGERS)
    with op.get_context().autocommit_block():
        _fill()
        # An index a failed build left invalid is built again.
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_database_rows_order")
        op.execute(
            "CREATE INDEX CONCURRENTLY ix_database_rows_order ON database_rows "
            "(database_id, coalesce(position, 'Infinity'::float8), id)"
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_pages_live_rows")
        op.execute(
            "CREATE INDEX CONCURRENTLY ix_pages_live_rows ON pages (parent_id, id) "
            "INCLUDE (project_id, level_rank, audience_id) "
            "WHERE kind = 'row' AND trashed_at IS NULL"
        )
        op.execute("ANALYZE database_rows")


def downgrade() -> None:
    op.execute("DROP INDEX ix_pages_live_rows")
    op.execute("DROP INDEX ix_database_rows_order")
    op.execute("DROP TRIGGER ensure_row_values ON pages")
    op.execute("DROP TRIGGER follow_row_database ON pages")
    op.execute("DROP TRIGGER set_row_database ON database_rows")
    for function in ("ensure_row_values", "follow_row_database", "set_row_database"):
        op.execute(f"DROP FUNCTION {function}()")
    op.execute("ALTER TABLE database_rows DROP COLUMN database_id")
    op.execute("ALTER TABLE pages DROP COLUMN memory_sync_writer")
