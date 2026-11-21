"""track fact text authors

Revision ID: 1a8e679fd821
Revises: 30310051e284
Create Date: 2026-11-21 11:35:31.633804

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1a8e679fd821"
down_revision: str | Sequence[str] | None = "30310051e284"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "memory_items",
        sa.Column(
            "fact_text_authors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("memory_items", "fact_text_authors")
