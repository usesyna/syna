"""Keep the page of a row in a template.

Revision ID: 7e2b9d4c6a10
Revises: b42c39d882e0
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7e2b9d4c6a10"
down_revision: str | Sequence[str] | None = "b42c39d882e0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("database_templates", sa.Column("state", sa.LargeBinary(), nullable=True))
    op.add_column(
        "database_templates",
        sa.Column(
            "has_content",
            sa.Boolean(),
            sa.Computed("state IS NOT NULL", persisted=True),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("database_templates", "has_content")
    op.drop_column("database_templates", "state")
