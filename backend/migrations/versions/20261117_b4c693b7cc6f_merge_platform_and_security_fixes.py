"""merge platform and security fixes

Revision ID: b4c693b7cc6f
Revises: 033a1bc5a2ea, a7445f7e4b36
Create Date: 2026-11-17 01:17:28.034245

"""

from collections.abc import Sequence

revision: str = "b4c693b7cc6f"
down_revision: str | Sequence[str] | None = ("033a1bc5a2ea", "a7445f7e4b36")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
