"""database task settings

Revision ID: 9902684ac999
Revises: eb64186bb215
Create Date: 2026-11-21 12:36:24.194427

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9902684ac999"
down_revision: str | Sequence[str] | None = "eb64186bb215"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "databases",
        sa.Column(
            "task_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("databases", "task_settings")
