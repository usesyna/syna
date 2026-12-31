"""What was changed in a row before it was here, as the product it comes from kept it.

Revision ID: e4b8d2a6f913
Revises: d7a3c5e19b84
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e4b8d2a6f913"
down_revision: str | Sequence[str] | None = "d7a3c5e19b84"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "database_row_changes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("row_id", sa.Uuid(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("author_name", sa.String(length=120), nullable=True),
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_database_row_changes")),
    )
    op.create_index(
        op.f("ix_database_row_changes_row_id_changed_at_id"),
        "database_row_changes",
        ["row_id", "changed_at", "id"],
    )
    op.create_index(
        op.f("ix_database_row_changes_author_id"), "database_row_changes", ["author_id"]
    )
    # Last, so that the accounts and the rows are held for a moment only.
    op.create_foreign_key(
        op.f("fk_database_row_changes_row_id_database_rows"),
        "database_row_changes",
        "database_rows",
        ["row_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        op.f("fk_database_row_changes_author_id_users"),
        "database_row_changes",
        "users",
        ["author_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_table("database_row_changes")
