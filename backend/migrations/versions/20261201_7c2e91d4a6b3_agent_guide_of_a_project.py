"""Keep the agent guide of a project.

What the admins of a project tell the agents that work in it, as Markdown. It is a
setting of the project, not a page: nothing indexes it. When it was last cleared tells
every process to send the agents of the project the notice that it was withdrawn.

Revision ID: 7c2e91d4a6b3
Revises: 7c2e4b9a1d35
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c2e91d4a6b3"
down_revision: str | Sequence[str] | None = "7c2e4b9a1d35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("agent_guide", sa.Text(), server_default=sa.text("''"), nullable=False),
    )
    op.add_column(
        "projects", sa.Column("agent_guide_withdrawn_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("projects", "agent_guide_withdrawn_at")
    op.drop_column("projects", "agent_guide")
