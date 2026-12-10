"""merge agent author and anchor repair heads

Revision ID: b42c39d882e0
Revises: 5c1f8a3d6e72, a6c3f9d2e1b8
Create Date: 2026-12-10 20:38:24.734654

"""

from collections.abc import Sequence

revision: str = "b42c39d882e0"
down_revision: str | Sequence[str] | None = ("5c1f8a3d6e72", "a6c3f9d2e1b8")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
