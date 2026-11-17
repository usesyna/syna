"""merge ask and main heads

Revision ID: f01e9e0aa635
Revises: 0b323e0369ab, 99319c30ca9e
Create Date: 2026-11-17 04:36:19.758007

"""

from collections.abc import Sequence

revision: str = "f01e9e0aa635"
down_revision: str | Sequence[str] | None = ("0b323e0369ab", "99319c30ca9e")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
