"""What is sent twice is kept once: the attempt of a message, the capture of a receipt.

Revision ID: f1b6c8d2a470
Revises: c3f8a1d5e927
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1b6c8d2a470"
down_revision: str | Sequence[str] | None = "c3f8a1d5e927"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CAPTURE = "fk_capture_receipts_capture_id_captures"
_BY_CAPTURE = "ix_capture_receipts_capture_id"
_BY_ATTEMPT = "uq_messages_author_attempt"


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    # It can run again: what follows commits each step.
    op.add_column(
        "capture_receipts", sa.Column("capture_id", sa.Uuid(), nullable=True), if_not_exists=True
    )
    op.add_column(
        "capture_receipts", sa.Column("digest", sa.String(64), nullable=True), if_not_exists=True
    )
    op.execute(f"ALTER TABLE capture_receipts DROP CONSTRAINT IF EXISTS {_CAPTURE}")
    op.execute(
        f"ALTER TABLE capture_receipts ADD CONSTRAINT {_CAPTURE} "
        "FOREIGN KEY (capture_id) REFERENCES captures (id) ON DELETE SET NULL NOT VALID"
    )
    # The messages last: everybody reads them.
    op.add_column("messages", sa.Column("attempt_id", sa.Uuid(), nullable=True), if_not_exists=True)
    op.add_column(
        "messages", sa.Column("attempt_digest", sa.String(64), nullable=True), if_not_exists=True
    )
    with op.get_context().autocommit_block():
        # The one above ended with its transaction.
        op.execute("SET lock_timeout = '2s'")
        op.execute(f"ALTER TABLE capture_receipts VALIDATE CONSTRAINT {_CAPTURE}")
        # One left half built by a run that stopped is made again.
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_BY_CAPTURE}")
        op.execute(f"CREATE INDEX CONCURRENTLY {_BY_CAPTURE} ON capture_receipts (capture_id)")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_BY_ATTEMPT}")
        op.execute(
            f"CREATE UNIQUE INDEX CONCURRENTLY {_BY_ATTEMPT} ON messages (author_id, attempt_id) "
            "WHERE attempt_id IS NOT NULL"
        )
        op.execute("RESET lock_timeout")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Receipts of attempts mean nothing to the version before.
    op.execute("DELETE FROM capture_receipts WHERE message_key LIKE 'attempt:%'")
    # Their indexes and the constraint go with the columns.
    op.drop_column("capture_receipts", "capture_id")
    op.drop_column("capture_receipts", "digest")
    op.drop_column("messages", "attempt_id")
    op.drop_column("messages", "attempt_digest")
