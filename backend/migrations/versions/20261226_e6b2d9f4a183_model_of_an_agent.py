"""Which model of the workspace an agent works with.

Revision ID: e6b2d9f4a183
Revises: c3f9a6e07b52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e6b2d9f4a183"
down_revision: str | Sequence[str] | None = "c3f9a6e07b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "agents", sa.Column("model", sa.String(length=16), server_default="chat", nullable=False)
    )
    op.create_check_constraint(op.f("ck_agents_model"), "agents", "model IN ('chat', 'fast')")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_constraint(op.f("ck_agents_model"), "agents", type_="check")
    op.drop_column("agents", "model")
