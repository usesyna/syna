"""Remember the project in which a skill version was approved."""

import sqlalchemy as sa
from alembic import op

revision = "8a065c31e094"
down_revision = "3794a2104ddd"
branch_labels = None
depends_on = None


# A move suspended the latest approval even before its project was recorded.
# Older approvals across such a boundary have no reliably known project.
BACKFILL = """
    UPDATE skill_versions AS v SET approved_project_id = s.project_id
    FROM skills AS s
    WHERE v.skill_id = s.id AND v.state = 'approved'
      AND NOT EXISTS (
          SELECT 1 FROM skill_versions AS boundary
          WHERE boundary.skill_id = s.id AND boundary.suspended_at IS NOT NULL
            AND boundary.number >= v.number
      )
"""


def upgrade() -> None:
    op.add_column("skill_versions", sa.Column("approved_project_id", sa.Uuid(), nullable=True))
    op.execute(BACKFILL)


def downgrade() -> None:
    op.drop_column("skill_versions", "approved_project_id")
