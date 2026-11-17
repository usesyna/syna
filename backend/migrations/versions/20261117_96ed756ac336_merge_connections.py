"""merge connections

Revision ID: 96ed756ac336
Revises: 851612b6f605, e5945d6f4391
Create Date: 2026-11-17 02:12:37.859161

"""

from collections.abc import Sequence

revision: str = "96ed756ac336"
down_revision: str | Sequence[str] | None = ("851612b6f605", "e5945d6f4391")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
