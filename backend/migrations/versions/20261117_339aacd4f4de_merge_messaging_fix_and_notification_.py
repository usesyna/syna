"""merge messaging fix and notification heads

Revision ID: 339aacd4f4de
Revises: 365179d4b950, 6de54ee98627
Create Date: 2026-11-17 10:51:40.780719

"""

from collections.abc import Sequence

revision: str = "339aacd4f4de"
down_revision: str | Sequence[str] | None = ("365179d4b950", "6de54ee98627")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
