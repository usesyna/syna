"""automation run lease and outward operation keys

Revision ID: f19a4d6b0c52
Revises: e5b81f3c9a27
Create Date: 2026-11-17 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f19a4d6b0c52"
down_revision: str | Sequence[str] | None = "e5b81f3c9a27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A run belongs to its worker until then; past it, the sweeper runs it again.
    op.add_column(
        "automation_runs", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True)
    )
    # An outward action is recorded before it is sent, under a key stable across redeliveries.
    op.add_column("automation_outbound_writes", sa.Column("key", sa.String(300), nullable=True))
    op.add_column(
        "automation_outbound_writes",
        sa.Column("status", sa.String(16), server_default=sa.text("'done'"), nullable=False),
    )
    op.alter_column("automation_outbound_writes", "url", existing_type=sa.Text(), nullable=True)
    op.create_unique_constraint(
        op.f("uq_automation_outbound_writes_key"), "automation_outbound_writes", ["key"]
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_automation_outbound_writes_key"), "automation_outbound_writes", type_="unique"
    )
    op.execute("DELETE FROM automation_outbound_writes WHERE url IS NULL")
    op.alter_column("automation_outbound_writes", "url", existing_type=sa.Text(), nullable=False)
    op.drop_column("automation_outbound_writes", "status")
    op.drop_column("automation_outbound_writes", "key")
    op.drop_column("automation_runs", "lease_until")
