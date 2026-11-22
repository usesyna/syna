"""preserve group draft identity for each reader

Revision ID: 3469ccbc93da
Revises: d9c43ea10a62
Create Date: 2026-11-22 13:05:45.583090

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3469ccbc93da"
down_revision: str | Sequence[str] | None = "d9c43ea10a62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversation_members",
        sa.Column("draft_identities", postgresql.ARRAY(sa.String(length=70)), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_members", "draft_identities")
