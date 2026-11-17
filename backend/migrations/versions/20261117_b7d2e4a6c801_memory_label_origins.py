"""who put each label of a memory item there

Revision ID: b7d2e4a6c801
Revises: f19a4d6b0c52
Create Date: 2026-11-17 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7d2e4a6c801"
down_revision: str | Sequence[str] | None = "f19a4d6b0c52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Label -> {"user_id": ...} or {"rule_id": ...}; labels that came with the source have none.
    op.add_column(
        "memory_items",
        sa.Column(
            "label_origins",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("memory_items", "label_origins")
