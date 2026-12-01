"""Keep the agent guide of a project.

What the admins of a project tell the agents that work in it, as Markdown. It is a
setting of the project, not a page: nothing indexes it.

Revision ID: 7c2e91d4a6b3
Revises: 58a933f8ae43
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c2e91d4a6b3"
down_revision: str | Sequence[str] | None = "58a933f8ae43"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("agent_guide", sa.Text(), server_default=sa.text("''"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("projects", "agent_guide")
