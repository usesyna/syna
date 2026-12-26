"""Pages of a file read from a scan, and the state of a file while they are being read.

Revision ID: e94a1c7d2f60
Revises: f4b8d1c62e97
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e94a1c7d2f60"
down_revision: str | Sequence[str] | None = "f4b8d1c62e97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = ("queued", "done", "no_text", "unsupported", "too_large", "failed")


def _states(*states: str) -> None:
    name = op.f("ck_memory_files_extraction_state")
    op.drop_constraint(name, "memory_files", type_="check")
    allowed = ", ".join(f"'{state}'" for state in states)
    op.create_check_constraint(name, "memory_files", f"extraction_state IN ({allowed})")


def upgrade() -> None:
    # On its own and first: files are never held, what came before is saved and its locks
    # end, and it can run again.
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_memory_files_queued")
        op.execute(
            "CREATE INDEX CONCURRENTLY ix_memory_files_queued "
            "ON memory_files (extraction_requested_at) "
            "WHERE extraction_state IN ('queued', 'scanning')"
        )
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("memory_files", sa.Column("scanned_pages", sa.Integer(), nullable=True))
    _states("queued", "scanning", *STATES[1:])


def downgrade() -> None:
    # The index stays as it is: it finds the queued files of the version before too.
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute(
        "UPDATE memory_files SET extraction_state = 'queued' WHERE extraction_state = 'scanning'"
    )
    _states(*STATES)
    op.drop_column("memory_files", "scanned_pages")
