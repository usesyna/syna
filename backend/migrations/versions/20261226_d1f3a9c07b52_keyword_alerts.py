"""Words a person asked to be notified of.

Revision ID: d1f3a9c07b52
Revises: c7a1e5f2048b
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f3a9c07b52"
down_revision: str | Sequence[str] | None = "c7a1e5f2048b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_settings",
        sa.Column("keywords", sa.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("notification_settings", "keywords")
