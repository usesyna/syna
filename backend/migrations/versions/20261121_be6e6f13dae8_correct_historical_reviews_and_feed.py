"""Superseded by consolidated revision a5b1cf20e6d9.

Revision ID: be6e6f13dae8
"""

from collections.abc import Sequence

revision: str = "be6e6f13dae8"
down_revision: str | Sequence[str] | None = "9767ee78e747"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
