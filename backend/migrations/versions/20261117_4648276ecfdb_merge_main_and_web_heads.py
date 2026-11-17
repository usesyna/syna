"""merge main and web heads

Revision ID: 4648276ecfdb
Revises: 8b3e5a91c7d2, b54792941b4c
Create Date: 2026-11-17 13:03:55.844654

"""

from collections.abc import Sequence

revision: str = "4648276ecfdb"
down_revision: str | Sequence[str] | None = ("8b3e5a91c7d2", "b54792941b4c")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
