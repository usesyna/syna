"""merge files

Revision ID: 851612b6f605
Revises: 26d204a6cafa, 7e450ff9cca7
Create Date: 2026-11-17 02:09:24.930837

"""

from collections.abc import Sequence

revision: str = "851612b6f605"
down_revision: str | Sequence[str] | None = ("26d204a6cafa", "7e450ff9cca7")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
