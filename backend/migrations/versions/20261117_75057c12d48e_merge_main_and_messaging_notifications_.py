"""merge main and messaging notifications heads

Revision ID: 75057c12d48e
Revises: a78e9cc7c3e6, 339aacd4f4de
Create Date: 2026-11-17 11:59:09.823921

"""

from collections.abc import Sequence

revision: str = "75057c12d48e"
down_revision: str | Sequence[str] | None = ("a78e9cc7c3e6", "339aacd4f4de")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
