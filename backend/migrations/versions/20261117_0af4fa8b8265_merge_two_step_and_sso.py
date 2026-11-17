"""merge two-step and sso

Revision ID: 0af4fa8b8265
Revises: 4902ce927257, a9314cfc920b
Create Date: 2026-11-17 02:45:32.454510

"""

from collections.abc import Sequence

revision: str = "0af4fa8b8265"
down_revision: str | Sequence[str] | None = ("4902ce927257", "a9314cfc920b")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
