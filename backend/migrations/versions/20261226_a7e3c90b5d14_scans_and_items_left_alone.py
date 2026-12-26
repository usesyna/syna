"""What scanned pages said while others are missing, and the items left alone by a rule.

Revision ID: a7e3c90b5d14
Revises: c83d5f1a9e27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7e3c90b5d14"
down_revision: str | Sequence[str] | None = "c83d5f1a9e27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "memory_files",
        sa.Column("scan_texts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "memory_files",
        sa.Column("scan_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "memory_files", sa.Column("scan_started_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "automation_held_items", sa.Column("left_revision", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Without the column they would wait again.
    op.execute("DELETE FROM automation_held_items WHERE left_revision IS NOT NULL")
    op.drop_column("automation_held_items", "left_revision")
    op.drop_column("memory_files", "scan_started_at")
    op.drop_column("memory_files", "scan_attempts")
    op.drop_column("memory_files", "scan_texts")
