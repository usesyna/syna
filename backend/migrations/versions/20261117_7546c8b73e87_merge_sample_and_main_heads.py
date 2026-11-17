"""merge sample and main heads

Revision ID: 7546c8b73e87
Revises: 27be1e5154c6, 2a9597d51041
Create Date: 2026-11-17 04:09:35.228275

"""

from collections.abc import Sequence

revision: str = "7546c8b73e87"
down_revision: str | Sequence[str] | None = ("27be1e5154c6", "2a9597d51041")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
