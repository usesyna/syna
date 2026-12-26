"""Pages of a file read from a scan, and the state of a file while they are being read.

Revision ID: e94a1c7d2f60
Revises: c6f2d9a57b48
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e94a1c7d2f60"
down_revision: str | Sequence[str] | None = "c6f2d9a57b48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = ("queued", "done", "no_text", "unsupported", "too_large", "failed")


def _states(*states: str) -> None:
    name = op.f("ck_memory_files_extraction_state")
    op.drop_constraint(name, "memory_files", type_="check")
    allowed = ", ".join(f"'{state}'" for state in states)
    op.create_check_constraint(name, "memory_files", f"extraction_state IN ({allowed})")


def _waiting(where: str) -> None:
    op.drop_index("ix_memory_files_queued", table_name="memory_files")
    op.create_index(
        "ix_memory_files_queued",
        "memory_files",
        ["extraction_requested_at"],
        postgresql_where=sa.text(where),
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("memory_files", sa.Column("scanned_pages", sa.Integer(), nullable=True))
    _states("queued", "scanning", *STATES[1:])
    _waiting("extraction_state IN ('queued', 'scanning')")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute(
        "UPDATE memory_files SET extraction_state = 'queued' WHERE extraction_state = 'scanning'"
    )
    _states(*STATES)
    _waiting("extraction_state = 'queued'")
    op.drop_column("memory_files", "scanned_pages")
