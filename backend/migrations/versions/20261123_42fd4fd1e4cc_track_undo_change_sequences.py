"""Track undo change sequences.

Revision ID: 42fd4fd1e4cc
Revises: 9bb0b37eac17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "42fd4fd1e4cc"
down_revision: str | Sequence[str] | None = "9bb0b37eac17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "attachments",
    "database_forms",
    "database_rows",
    "database_templates",
    "database_views",
    "databases",
    "whiteboard_images",
)
# Content changes are represented by updated_at/version. Track tree and metadata
# changes too while leaving the deferred recent-changes publisher as it is.
TREE_FIELDS = {
    "pages": (
        "project_id",
        "parent_id",
        "position",
        "level_rank",
        "audience_id",
        "trashed_at",
        "updated_at",
        "version",
        "title",
        "icon",
        "full_width",
        "show_subpages",
        "show_backlinks",
        "cover_attachment_id",
        "cover_token",
        "cover_offset",
        "owner_id",
        "owner_assignment_id",
        "verified_at",
        "verification_expires_at",
        "verified_by_id",
        "source_ids",
        "has_inserted_answer",
    ),
    "whiteboards": (
        "project_id",
        "parent_page_id",
        "position",
        "level_rank",
        "trashed_at",
        "updated_at",
        "version",
        "title",
    ),
}


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION stamp_undo_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.change_seq := nextval('recent_changes_seq');
            NEW.change_xid := pg_current_xact_id()::text::bigint;
            RETURN NEW;
        END
        $$;
        CREATE FUNCTION stamp_tree_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.tree_change_seq := nextval('recent_changes_seq');
            RETURN NEW;
        END
        $$;
    """)
    for table in TABLES:
        op.add_column(table, sa.Column("change_seq", sa.BigInteger(), nullable=True))
        op.add_column(table, sa.Column("change_xid", sa.BigInteger(), nullable=True))
        op.execute(f"""
            CREATE TRIGGER stamp_undo_insert BEFORE INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION stamp_undo_change()
        """)
        op.execute(f"""
            CREATE TRIGGER stamp_undo_update BEFORE UPDATE ON {table}
            FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM NEW.*)
            EXECUTE FUNCTION stamp_undo_change()
        """)
    for table, fields in TREE_FIELDS.items():
        old = ", ".join(f"OLD.{field}" for field in fields)
        new = ", ".join(f"NEW.{field}" for field in fields)
        op.add_column(table, sa.Column("tree_change_seq", sa.BigInteger(), nullable=True))
        op.execute(f"""
            CREATE TRIGGER stamp_undo_insert BEFORE INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION stamp_tree_change()
        """)
        op.execute(f"""
            CREATE TRIGGER stamp_undo_update BEFORE UPDATE OF {", ".join(fields)} ON {table}
            FOR EACH ROW WHEN (({old}) IS DISTINCT FROM ({new}))
            EXECUTE FUNCTION stamp_tree_change()
        """)


def downgrade() -> None:
    for table in (*TABLES, *TREE_FIELDS):
        op.execute(f"DROP TRIGGER stamp_undo_update ON {table}")
        op.execute(f"DROP TRIGGER stamp_undo_insert ON {table}")
    for table in TREE_FIELDS:
        op.drop_column(table, "tree_change_seq")
    for table in TABLES:
        op.drop_column(table, "change_xid")
        op.drop_column(table, "change_seq")
    op.execute("DROP FUNCTION stamp_tree_change()")
    op.execute("DROP FUNCTION stamp_undo_change()")
