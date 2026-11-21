"""track recent changes in commit order

Revision ID: 3f71d526a58c
Revises: 1a8e679fd821
Create Date: 2026-11-21 12:21:29.266187

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3f71d526a58c"
down_revision: str | Sequence[str] | None = "1a8e679fd821"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    op.execute("CREATE SEQUENCE recent_changes_seq AS bigint")
    # Deferred triggers run at commit, when the writer already holds the row locks.
    # The advisory lock keeps the order of published positions the same as commit order.
    op.execute(
        """
        CREATE FUNCTION stamp_recent_change() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            position bigint;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended('syna.recent_changes', 0));
            position := nextval('recent_changes_seq');
            EXECUTE format(
                'UPDATE %I.%I SET change_seq = $1,
                    created_change_seq = CASE WHEN $2 THEN $1 ELSE created_change_seq END
                 WHERE id = $3', TG_TABLE_SCHEMA, TG_TABLE_NAME
            ) USING position, TG_OP = 'INSERT', NEW.id;
            RETURN NULL;
        END
        $$
        """
    )
    for table in TABLES:
        op.add_column(table, sa.Column("change_seq", sa.BigInteger(), nullable=True))
        op.add_column(table, sa.Column("created_change_seq", sa.BigInteger(), nullable=True))
        op.create_index(op.f(f"ix_{table}_change_seq"), table, ["change_seq"])
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER stamp_recent_change
            AFTER INSERT OR UPDATE OF updated_at ON {table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION stamp_recent_change()
            """
        )


def downgrade() -> None:
    op.execute("SET CONSTRAINTS stamp_recent_change IMMEDIATE")
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER stamp_recent_change ON {table}")
        op.drop_index(op.f(f"ix_{table}_change_seq"), table_name=table)
        op.drop_column(table, "created_change_seq")
        op.drop_column(table, "change_seq")
    op.execute("DROP FUNCTION stamp_recent_change()")
    op.execute("DROP SEQUENCE recent_changes_seq")
