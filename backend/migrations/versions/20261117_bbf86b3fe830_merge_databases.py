"""merge databases

Revision ID: bbf86b3fe830
Revises: 1daf38656a24, 855ac3718d80
Create Date: 2026-11-17 02:51:29.499759

"""

from collections.abc import Sequence

revision: str = "bbf86b3fe830"
down_revision: str | Sequence[str] | None = ("1daf38656a24", "855ac3718d80")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
