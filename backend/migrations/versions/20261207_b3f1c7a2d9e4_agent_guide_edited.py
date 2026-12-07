"""Remember when the agent guide of a project last changed, and who changed it."""

import sqlalchemy as sa
from alembic import op

revision = "b3f1c7a2d9e4"
down_revision = "8a065c31e094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "projects", sa.Column("agent_guide_edited_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "projects",
        sa.Column(
            "agent_guide_edited_by_id",
            sa.Uuid(),
            sa.ForeignKey(
                "users.id",
                name="fk_projects_agent_guide_edited_by_id_users",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("projects", "agent_guide_edited_by_id")
    op.drop_column("projects", "agent_guide_edited_at")
