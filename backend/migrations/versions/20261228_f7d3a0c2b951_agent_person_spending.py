"""What the agents of each person spend in a month.

Revision ID: f7d3a0c2b951
Revises: e6b2d9f1c840
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7d3a0c2b951"
down_revision: str | Sequence[str] | None = "e6b2d9f1c840"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "agent_person_spending",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(14, 8), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_agent_person_spending_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_agent_person_spending_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_person_spending")),
        sa.UniqueConstraint(
            "workspace_id",
            "user_id",
            "month",
            name=op.f("uq_agent_person_spending_workspace_id_user_id_month"),
        ),
    )
    op.create_index(op.f("ix_agent_person_spending_user_id"), "agent_person_spending", ["user_id"])
    # What this month cost already counts for the person behind each agent.
    op.execute(
        """
        INSERT INTO agent_person_spending (workspace_id, user_id, month, cost_usd)
        SELECT a.workspace_id, a.sponsor_id, s.month, sum(s.cost_usd)
        FROM agent_spending s JOIN agents a ON a.id = s.agent_id
        WHERE a.sponsor_id IS NOT NULL
          AND s.month = date_trunc('month', now() AT TIME ZONE 'UTC')::date
        GROUP BY a.workspace_id, a.sponsor_id, s.month
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_table("agent_person_spending")
