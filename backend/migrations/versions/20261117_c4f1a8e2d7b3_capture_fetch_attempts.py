"""capture fetch attempts

Revision ID: c4f1a8e2d7b3
Revises: b54792941b4c
Create Date: 2026-11-17 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4f1a8e2d7b3"
down_revision: str | Sequence[str] | None = "b54792941b4c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Runs of the job since the fetch was asked for; past a few it fails for good.
    op.add_column(
        "captures",
        sa.Column("fetch_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("captures", "fetch_attempts")
