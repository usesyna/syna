"""merge messaging

Revision ID: 1bb4ea22427c
Revises: 54883bd6a366, a9314cfc920b
Create Date: 2026-11-17 02:45:28.314715

"""

from collections.abc import Sequence

revision: str = "1bb4ea22427c"
down_revision: str | Sequence[str] | None = ("54883bd6a366", "a9314cfc920b")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
