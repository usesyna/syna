"""merge page width and main heads

Revision ID: 47a257c5da2b
Revises: 0e573ea46b20, 8b3e5a91c7d2
Create Date: 2026-11-17 13:47:20.593690

"""

from collections.abc import Sequence

revision: str = "47a257c5da2b"
down_revision: str | Sequence[str] | None = ("0e573ea46b20", "8b3e5a91c7d2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
