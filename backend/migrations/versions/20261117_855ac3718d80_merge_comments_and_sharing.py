"""merge comments and sharing

Revision ID: 855ac3718d80
Revises: 0af4fa8b8265, 8491fd72f069
Create Date: 2026-11-17 02:49:50.424887

"""

from collections.abc import Sequence

revision: str = "855ac3718d80"
down_revision: str | Sequence[str] | None = ("0af4fa8b8265", "8491fd72f069")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
