"""people: their own meeting link for calls

Revision ID: c9271534e750
Revises: e8b4e81307f3
Create Date: 2026-11-18 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9271534e750"
down_revision: str | Sequence[str] | None = "e8b4e81307f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("meeting_link", sa.String(length=1000), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "meeting_link")
