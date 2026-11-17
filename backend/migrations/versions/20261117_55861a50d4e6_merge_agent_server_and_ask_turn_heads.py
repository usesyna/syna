"""merge agent server and ask turn heads

Revision ID: 55861a50d4e6
Revises: dd9b668576ba, 5b2e9c41d7a3
Create Date: 2026-11-17 10:20:30.392885

"""

from collections.abc import Sequence

revision: str = "55861a50d4e6"
down_revision: str | Sequence[str] | None = ("dd9b668576ba", "5b2e9c41d7a3")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
