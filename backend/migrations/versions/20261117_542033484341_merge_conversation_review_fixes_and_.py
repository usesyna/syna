"""merge conversation review fixes and main heads

Revision ID: 542033484341
Revises: 91df871d6274, d8d09a03507e
Create Date: 2026-11-17 17:24:27.767547

"""

from collections.abc import Sequence

revision: str = "542033484341"
down_revision: str | Sequence[str] | None = ("91df871d6274", "d8d09a03507e")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
