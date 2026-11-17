"""merge pages

Revision ID: 845bfd73368d
Revises: b4c693b7cc6f, pages
Create Date: 2026-11-17 01:20:39.663421

"""

from collections.abc import Sequence

revision: str = "845bfd73368d"
down_revision: str | Sequence[str] | None = ("b4c693b7cc6f", "pages")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
