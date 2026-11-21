"""Track recent changes writer transaction IDs.

Revision ID: 668d24a45437
Revises: 64caded51bf3
Create Date: 2026-11-21 13:36:13.137483

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "668d24a45437"
down_revision: str | Sequence[str] | None = "64caded51bf3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def _replace_publisher(*, track_xid: bool) -> None:
    xid_assignment = "change_xid = pg_current_xact_id()::text::bigint," if track_xid else ""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION publish_recent_change() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            position bigint;
            published_at timestamptz;
        BEGIN
            published_at := nullif(current_setting('syna.recent_changes_published_at', true), '');
            IF published_at IS NULL THEN
                PERFORM pg_advisory_xact_lock(hashtextextended('syna.recent_changes', 0));
                published_at := clock_timestamp();
                PERFORM set_config('syna.recent_changes_published_at', published_at::text, true);
            END IF;
            position := nextval('recent_changes_seq');
            EXECUTE format(
                'UPDATE %I.%I SET change_seq = $1, change_at = $2,
                    {xid_assignment}
                    created_change_seq = CASE WHEN $3 THEN $1 ELSE created_change_seq END,
                    created_change_at = CASE WHEN $3 THEN $2 ELSE created_change_at END
                 WHERE id = $4', TG_TABLE_SCHEMA, TG_TABLE_NAME
            ) USING position, published_at, TG_OP = 'INSERT', NEW.id;
            RETURN NULL;
        END
        $$
        """
    )


def _lock_feed_tables() -> None:
    op.execute("LOCK TABLE memory_items, pages, whiteboards IN ACCESS EXCLUSIVE MODE")
    op.execute("SET CONSTRAINTS stamp_recent_change, stamp_recent_change_update IMMEDIATE")


def upgrade() -> None:
    _lock_feed_tables()
    # Existing positions were published before this migration acquired the table locks.
    for table in TABLES:
        op.add_column(table, sa.Column("change_xid", sa.BigInteger(), nullable=True))
    _replace_publisher(track_xid=True)


def downgrade() -> None:
    _lock_feed_tables()
    _replace_publisher(track_xid=False)
    for table in reversed(TABLES):
        op.drop_column(table, "change_xid")
