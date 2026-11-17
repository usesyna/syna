"""automation run inputs

Revision ID: 6b0e4d2c9f13
Revises: 47a257c5da2b
Create Date: 2026-11-17 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6b0e4d2c9f13"
down_revision: str | Sequence[str] | None = "47a257c5da2b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What a run read, for the history of runs on more than one item. Earlier runs have
    # none recorded: they are shown to nobody but through their single target.
    op.add_column(
        "automation_runs", sa.Column("input_ids", postgresql.ARRAY(sa.Uuid()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("automation_runs", "input_ids")
