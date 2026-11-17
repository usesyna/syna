"""merge main and sidebar heads

Revision ID: 957641cfaeff
Revises: 96b0d628d5c2, d8d09a03507e
Create Date: 2026-11-17 17:59:10.476421

"""

from collections.abc import Sequence

revision: str = "957641cfaeff"
down_revision: str | Sequence[str] | None = ("96b0d628d5c2", "d8d09a03507e")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
