"""Superseded by consolidated revision a5b1cf20e6d9.

Revision ID: 64caded51bf3
"""

from collections.abc import Sequence

revision: str = "64caded51bf3"
down_revision: str | Sequence[str] | None = ("be6e6f13dae8", "a5b1cf20e6d9")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
