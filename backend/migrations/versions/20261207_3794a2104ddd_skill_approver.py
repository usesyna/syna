"""Record who approved a skill version apart from the decision.

``skill_versions.decided_by_id`` is cleared when the person who decided is deleted, and a
published version would then name nobody as its approver. ``approved_by_id`` keeps the id
of who approved it, with no reference that a deletion clears. Approved versions take it
from their decision; one whose approver is no longer recorded keeps none, and is served
again only once approved anew.

Revision ID: 3794a2104ddd
Revises: 60655c6e1c90
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3794a2104ddd"
down_revision: str | Sequence[str] | None = "60655c6e1c90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("skill_versions", sa.Column("approved_by_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE skill_versions SET approved_by_id = decided_by_id "
        "WHERE state = 'approved' AND approved_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("skill_versions", "approved_by_id")
