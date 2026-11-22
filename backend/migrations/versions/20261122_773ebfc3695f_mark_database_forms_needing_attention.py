"""mark database forms needing attention

Revision ID: 773ebfc3695f
Revises: f103af360001
Create Date: 2026-11-22 20:13:33.842366

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "773ebfc3695f"
down_revision: str | Sequence[str] | None = "f103af360001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "database_forms",
        sa.Column("needs_attention", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("database_forms", "needs_attention")
