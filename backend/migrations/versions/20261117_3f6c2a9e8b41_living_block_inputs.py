"""living block inputs

Revision ID: 3f6c2a9e8b41
Revises: 1d8fe48305b9
Create Date: 2026-11-17 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3f6c2a9e8b41"
down_revision: str | Sequence[str] | None = "1d8fe48305b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Everything a block's content was generated from, not only what it cites.
    op.add_column(
        "automation_page_blocks",
        sa.Column(
            "input_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.execute("UPDATE automation_page_blocks SET input_ids = source_ids")


def downgrade() -> None:
    op.drop_column("automation_page_blocks", "input_ids")
