"""merge messaging and public links

Revision ID: c951feaac50b
Revises: 67bd4f9edd5d, 030c50a38b06
Create Date: 2026-11-17 04:32:32.473154

"""

from collections.abc import Sequence

revision: str = "c951feaac50b"
down_revision: str | Sequence[str] | None = ("67bd4f9edd5d", "030c50a38b06")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
