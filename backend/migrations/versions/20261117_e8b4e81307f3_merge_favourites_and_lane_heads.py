"""merge favourites and lane heads

Revision ID: e8b4e81307f3
Revises: 8cf5620ef813, d41e7a9c3b52
Create Date: 2026-11-17 20:00:50.424818

"""

from collections.abc import Sequence

revision: str = "e8b4e81307f3"
down_revision: str | Sequence[str] | None = ("8cf5620ef813", "d41e7a9c3b52")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
