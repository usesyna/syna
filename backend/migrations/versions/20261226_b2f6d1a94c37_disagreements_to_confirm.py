"""Whether a disagreement is told of before someone who edits both sources decides.

Revision ID: b2f6d1a94c37
Revises: a7e3c90b5d14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2f6d1a94c37"
down_revision: str | Sequence[str] | None = "a7e3c90b5d14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "memory_fact_contradictions",
        sa.Column("confirmed", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Without the column everyone would be told of them.
    op.execute("DELETE FROM memory_fact_contradictions WHERE status = 'open' AND NOT confirmed")
    op.drop_column("memory_fact_contradictions", "confirmed")
