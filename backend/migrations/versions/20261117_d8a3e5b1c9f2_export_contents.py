"""export contents

Revision ID: d8a3e5b1c9f2
Revises: c4f1a8e2d7b3
Create Date: 2026-11-17 23:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8a3e5b1c9f2"
down_revision: str | Sequence[str] | None = "c4f1a8e2d7b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What the file of an export holds (highest level, projects, private audiences), recorded
    # when it is built. An export built before has none and can no longer be downloaded.
    op.add_column(
        "exports", sa.Column("contents", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("exports", "contents")
