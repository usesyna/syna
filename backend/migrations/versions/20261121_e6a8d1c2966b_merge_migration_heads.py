"""merge migration heads

Revision ID: e6a8d1c2966b
Revises: 3d64fe820fc0, 82bea0e64171, e819b9d5ae94
Create Date: 2026-11-21 14:33:29.419174

"""

from collections.abc import Sequence

revision: str = "e6a8d1c2966b"
down_revision: str | Sequence[str] | None = ("3d64fe820fc0", "82bea0e64171", "e819b9d5ae94")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
