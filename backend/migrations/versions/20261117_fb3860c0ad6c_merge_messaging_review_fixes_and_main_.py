"""merge messaging review fixes and main heads

Revision ID: fb3860c0ad6c
Revises: 47a257c5da2b, c7b2e05d4a19
Create Date: 2026-11-17 14:50:37.684446

"""

from collections.abc import Sequence

revision: str = "fb3860c0ad6c"
down_revision: str | Sequence[str] | None = ("47a257c5da2b", "c7b2e05d4a19")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
