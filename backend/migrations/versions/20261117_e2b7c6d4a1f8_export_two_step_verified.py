"""export two step verified

Revision ID: e2b7c6d4a1f8
Revises: d8a3e5b1c9f2
Create Date: 2026-11-17 23:20:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2b7c6d4a1f8"
down_revision: str | Sequence[str] | None = "d8a3e5b1c9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The request of an export satisfied the workspace's two-step requirement.
    op.add_column(
        "exports",
        sa.Column(
            "two_step_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("exports", "two_step_verified")
