"""merge migration heads

Revision ID: 757ee3f23a24
Revises: 9902684ac999, e6a8d1c2966b, f038a89273d2
Create Date: 2026-11-21 15:16:54.123579

"""

from collections.abc import Sequence

revision: str = "757ee3f23a24"
down_revision: str | Sequence[str] | None = ("9902684ac999", "e6a8d1c2966b", "f038a89273d2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
