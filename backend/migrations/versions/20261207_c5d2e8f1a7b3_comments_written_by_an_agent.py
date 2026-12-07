"""Comments written by an agent: who wrote them for their author, and its client."""

import sqlalchemy as sa
from alembic import op

revision = "c5d2e8f1a7b3"
down_revision = "b3f1c7a2d9e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "comments",
        sa.Column(
            "agent",
            sa.Enum(
                "mcp",
                "assistant",
                name="agent",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
    )
    op.add_column("comments", sa.Column("agent_client", sa.String(120), nullable=True))


def downgrade() -> None:
    op.drop_column("comments", "agent_client")
    op.drop_column("comments", "agent")
