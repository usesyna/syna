"""merge sample top-up and main heads

Revision ID: d8d09a03507e
Revises: c3f1a9d27e54, 4bf2f9d014b5
Create Date: 2026-11-17 16:56:21.509589

"""

from collections.abc import Sequence

revision: str = "d8d09a03507e"
down_revision: str | Sequence[str] | None = ("c3f1a9d27e54", "4bf2f9d014b5")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
