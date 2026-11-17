"""merge ops and main heads

Revision ID: 47d9acce408a
Revises: 74b9da1ef784, dd9b668576ba
Create Date: 2026-11-17 05:11:25.769809

"""

from collections.abc import Sequence

revision: str = "47d9acce408a"
down_revision: str | Sequence[str] | None = ("74b9da1ef784", "dd9b668576ba")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
