"""merge review fixes and lane heads

Revision ID: 8c66c0f66f69
Revises: 957641cfaeff, 542033484341
Create Date: 2026-11-17 18:04:00.825836

"""

from collections.abc import Sequence

revision: str = "8c66c0f66f69"
down_revision: str | Sequence[str] | None = ("957641cfaeff", "542033484341")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
