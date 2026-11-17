"""merge page width and main heads

Revision ID: d838e25d95a2
Revises: 4648276ecfdb, 47a257c5da2b
Create Date: 2026-11-17 14:54:17.234423

"""

from collections.abc import Sequence

revision: str = "d838e25d95a2"
down_revision: str | Sequence[str] | None = ("4648276ecfdb", "47a257c5da2b")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
