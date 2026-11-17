"""messaging: attachments owned by another domain have no project

Revision ID: 6d9adae56595
Revises: 4e79746e2a12
Create Date: 2026-11-17 01:43:55.655752

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6d9adae56595"
down_revision: str | Sequence[str] | None = "4e79746e2a12"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("attachments", "project_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("attachments", "level_rank", existing_type=sa.INTEGER(), nullable=True)
    op.create_check_constraint(
        op.f("ck_attachments_project_and_level_together"),
        "attachments",
        "(project_id IS NULL) = (level_rank IS NULL)",
    )


def downgrade() -> None:
    # Attachments without a project cannot exist in the previous schema.
    op.execute("DELETE FROM attachments WHERE project_id IS NULL")
    op.drop_constraint(
        op.f("ck_attachments_project_and_level_together"), "attachments", type_="check"
    )
    op.alter_column("attachments", "level_rank", existing_type=sa.INTEGER(), nullable=False)
    op.alter_column("attachments", "project_id", existing_type=sa.UUID(), nullable=False)
