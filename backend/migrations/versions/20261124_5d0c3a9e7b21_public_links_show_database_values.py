"""Public links show database values once confirmed for them.

Revision ID: 5d0c3a9e7b21
Revises: f3ad86c225b7
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5d0c3a9e7b21"
down_revision: str | Sequence[str] | None = "f3ad86c225b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing links were confirmed when databases showed no values: they keep that grant.
    op.add_column(
        "public_links",
        sa.Column("database_values", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("public_links", "database_values")
