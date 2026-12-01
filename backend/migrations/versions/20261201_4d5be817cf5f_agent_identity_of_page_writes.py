"""Remember which agent wrote a page revision and the last change of a page.

Revision ID: 4d5be817cf5f
Revises: 482b5b0efb85
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "4d5be817cf5f"
down_revision: str | Sequence[str] | None = "482b5b0efb85"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("page_revisions", sa.Column("agent_token_id", sa.Uuid(), nullable=True))
    op.add_column("page_revisions", sa.Column("agent_client", sa.String(length=120), nullable=True))
    op.add_column(
        "pages",
        sa.Column("updated_by_agent", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pages", "updated_by_agent")
    op.drop_column("page_revisions", "agent_client")
    op.drop_column("page_revisions", "agent_token_id")
