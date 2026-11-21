"""Superseded by consolidated revision a5b1cf20e6d9.

Revision ID: 3f71d526a58c
"""

from collections.abc import Sequence

revision: str = "3f71d526a58c"
down_revision: str | Sequence[str] | None = "1a8e679fd821"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
