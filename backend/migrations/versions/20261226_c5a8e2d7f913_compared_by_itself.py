"""Whether two facts that an answer found to disagree were also compared by themselves.

Revision ID: c5a8e2d7f913
Revises: b2f6d1a94c37
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5a8e2d7f913"
down_revision: str | Sequence[str] | None = "b2f6d1a94c37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "memory_fact_contradictions",
        sa.Column("judged", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_column("memory_fact_contradictions", "judged")
