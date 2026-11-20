"""merge page sections and ask turn provenance

Revision ID: 30310051e284
Revises: 0b63ef03ffae, caf19fd5405e
Create Date: 2026-11-20 21:25:12.144248

"""

from collections.abc import Sequence

revision: str = "30310051e284"
down_revision: str | Sequence[str] | None = ("0b63ef03ffae", "caf19fd5405e")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
