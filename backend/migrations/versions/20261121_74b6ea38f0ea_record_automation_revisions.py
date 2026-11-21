"""record automation revisions

Revision ID: 74b6ea38f0ea
Revises: 87f0cb94663c
Create Date: 2026-11-21 13:40:07.637475

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "74b6ea38f0ea"
down_revision: str | Sequence[str] | None = "87f0cb94663c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "automation_rules",
        sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("automation_runs", sa.Column("revision", sa.Integer(), nullable=True))
    op.add_column(
        "automation_runs", sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("automation_runs", "scheduled_at")
    op.drop_column("automation_runs", "revision")
    op.drop_column("automation_rules", "revision")
