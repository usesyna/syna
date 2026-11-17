"""merge messaging and operations heads

Revision ID: 9a43d7bff75f
Revises: 75057c12d48e, ae421bb99f0d
Create Date: 2026-11-17 12:18:47.088244

"""

from collections.abc import Sequence

revision: str = "9a43d7bff75f"
down_revision: str | Sequence[str] | None = ("75057c12d48e", "ae421bb99f0d")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
