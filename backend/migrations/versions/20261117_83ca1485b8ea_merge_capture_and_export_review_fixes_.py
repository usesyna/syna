"""merge capture and export review fixes and main heads

Revision ID: 83ca1485b8ea
Revises: e2b7c6d4a1f8, fb3860c0ad6c
Create Date: 2026-11-17 14:58:14.770650

"""

from collections.abc import Sequence

revision: str = "83ca1485b8ea"
down_revision: str | Sequence[str] | None = ("e2b7c6d4a1f8", "fb3860c0ad6c")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
