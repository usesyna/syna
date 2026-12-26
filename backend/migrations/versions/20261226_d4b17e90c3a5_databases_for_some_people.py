"""Databases kept for some people of their project.

Revision ID: d4b17e90c3a5
Revises: a3f8d61c9b27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b17e90c3a5"
down_revision: str | Sequence[str] | None = "a3f8d61c9b27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "databases",
        sa.Column("restricted_to", postgresql.JSONB(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT 1 FROM databases WHERE restricted_to IS NOT NULL LIMIT 1")):
        raise RuntimeError("Open every database kept for some people before going back")
    op.drop_column("databases", "restricted_to")
