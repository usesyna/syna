"""merge automations and main heads

Revision ID: a6a24f736fd3
Revises: bc8d34457dba, fb4788a6c8a6
Create Date: 2026-11-17 03:53:29.907302

"""

from collections.abc import Sequence

revision: str = "a6a24f736fd3"
down_revision: str | Sequence[str] | None = ("bc8d34457dba", "fb4788a6c8a6")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
