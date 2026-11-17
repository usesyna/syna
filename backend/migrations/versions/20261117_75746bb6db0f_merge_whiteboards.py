"""merge whiteboards

Revision ID: 75746bb6db0f
Revises: 96ed756ac336, e1096761e4fa
Create Date: 2026-11-17 02:19:24.891051

"""

from collections.abc import Sequence

revision: str = "75746bb6db0f"
down_revision: str | Sequence[str] | None = ("96ed756ac336", "e1096761e4fa")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
