"""merge messaging and two-step

Revision ID: 0cb950d83a6a
Revises: f522f9d50a80, 855ac3718d80
Create Date: 2026-11-17 02:53:42.453253

"""

from collections.abc import Sequence

revision: str = "0cb950d83a6a"
down_revision: str | Sequence[str] | None = ("f522f9d50a80", "855ac3718d80")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
