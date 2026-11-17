"""automation preview counts

Revision ID: 9d4a7f1e2b60
Revises: 6b0e4d2c9f13
Create Date: 2026-11-17 20:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9d4a7f1e2b60"
down_revision: str | Sequence[str] | None = "6b0e4d2c9f13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_preview_counts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("calls", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_preview_counts")),
        sa.UniqueConstraint(
            "key", "window_start", name=op.f("uq_automation_preview_counts_key_window_start")
        ),
    )


def downgrade() -> None:
    op.drop_table("automation_preview_counts")
