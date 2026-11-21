"""Superseded by consolidated revision a5b1cf20e6d9.

Revision ID: 9767ee78e747
"""

from collections.abc import Sequence

revision: str = "9767ee78e747"
down_revision: str | Sequence[str] | None = "3f71d526a58c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
