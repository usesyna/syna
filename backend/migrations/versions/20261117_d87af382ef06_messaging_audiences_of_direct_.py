"""messaging: audiences of direct conversations

Revision ID: d87af382ef06
Revises: a9322abc37e3
Create Date: 2026-11-17 04:06:02.328117

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d87af382ef06"
down_revision: str | Sequence[str] | None = "a9322abc37e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "audiences",
        sa.Column("direct", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(
        "UPDATE audiences SET direct = true FROM conversations "
        "WHERE conversations.audience_id = audiences.id AND conversations.kind <> 'channel'"
    )


def downgrade() -> None:
    op.drop_column("audiences", "direct")
