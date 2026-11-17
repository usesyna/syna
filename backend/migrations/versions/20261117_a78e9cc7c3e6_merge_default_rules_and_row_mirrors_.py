"""merge default rules and row mirrors heads

Revision ID: a78e9cc7c3e6
Revises: 1d8fe48305b9, cd50edb7fdbf
Create Date: 2026-11-17 11:46:54.117318

"""

from collections.abc import Sequence

revision: str = "a78e9cc7c3e6"
down_revision: str | Sequence[str] | None = ("1d8fe48305b9", "cd50edb7fdbf")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
