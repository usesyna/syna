"""merge public link scope and row mirror rebuild heads

Revision ID: 0b323e0369ab
Revises: 030c50a38b06, 78915f9e409b
Create Date: 2026-11-17 04:34:21.877625

"""

from collections.abc import Sequence

revision: str = "0b323e0369ab"
down_revision: str | Sequence[str] | None = ("030c50a38b06", "78915f9e409b")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
