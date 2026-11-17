"""merge frontend lane and main heads

Revision ID: 5cebb272e158
Revises: 1d8fe48305b9, f01e9e0aa635
Create Date: 2026-11-17 10:43:46.890103

"""

from collections.abc import Sequence

revision: str = "5cebb272e158"
down_revision: str | Sequence[str] | None = ("1d8fe48305b9", "f01e9e0aa635")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
