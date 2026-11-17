"""merge database follow-ups and features heads

Revision ID: dd9b668576ba
Revises: 0b323e0369ab, 7546c8b73e87
Create Date: 2026-11-17 05:07:24.160375

"""

from collections.abc import Sequence

revision: str = "dd9b668576ba"
down_revision: str | Sequence[str] | None = ("0b323e0369ab", "7546c8b73e87")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
