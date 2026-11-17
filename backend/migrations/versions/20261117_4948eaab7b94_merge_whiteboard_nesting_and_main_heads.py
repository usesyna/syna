"""merge whiteboard nesting and main heads

Revision ID: 4948eaab7b94
Revises: 4783868b3012, b54792941b4c
Create Date: 2026-11-17 12:59:39.429270

"""

from collections.abc import Sequence

revision: str = "4948eaab7b94"
down_revision: str | Sequence[str] | None = ("4783868b3012", "b54792941b4c")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
