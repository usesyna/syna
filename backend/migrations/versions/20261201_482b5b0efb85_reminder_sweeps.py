"""Track due reminder sweeps and match their UUIDv5 targets in queries."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "482b5b0efb85"
down_revision: str | Sequence[str] | None = "0361caa99e72"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
    op.create_table(
        "reminder_sweeps",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("swept_through", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # Some installations already ran the amended calendar feed revision.
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table("reminder_sweeps")
