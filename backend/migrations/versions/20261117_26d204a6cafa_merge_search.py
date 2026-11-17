"""merge search

Revision ID: 26d204a6cafa
Revises: 40746ccf5ccc, defe582ca270
Create Date: 2026-11-17 02:05:46.980838

"""

from collections.abc import Sequence

revision: str = "26d204a6cafa"
down_revision: str | Sequence[str] | None = ("40746ccf5ccc", "defe582ca270")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
