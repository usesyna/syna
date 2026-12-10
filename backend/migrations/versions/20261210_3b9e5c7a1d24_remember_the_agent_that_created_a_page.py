"""Remember the agent that created a page for a person.

Revision ID: 3b9e5c7a1d24
Revises: 4d8e2a6c1f93
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3b9e5c7a1d24"
down_revision: str | Sequence[str] | None = "4d8e2a6c1f93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column("created_by_agent", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pages", "created_by_agent")
