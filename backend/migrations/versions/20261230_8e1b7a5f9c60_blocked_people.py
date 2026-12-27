"""Who blocked whom.

Revision ID: 8e1b7a5f9c60
Revises: 5c3f8b0e6d42
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e1b7a5f9c60"
down_revision: str | Sequence[str] | None = "5c3f8b0e6d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "user_blocks",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("blocker_id", sa.Uuid(), nullable=False),
        sa.Column("blocked_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("blocker_id <> blocked_id", name=op.f("ck_user_blocks_someone_else")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_blocks")),
        sa.UniqueConstraint(
            "blocker_id", "blocked_id", name=op.f("uq_user_blocks_blocker_id_blocked_id")
        ),
    )
    op.create_index(op.f("ix_user_blocks_blocked_id"), "user_blocks", ["blocked_id"])
    # Last, so that the accounts are held for a moment only.
    for column in ("blocker_id", "blocked_id"):
        op.create_foreign_key(
            op.f(f"fk_user_blocks_{column}_users"),
            "user_blocks",
            "users",
            [column],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_table("user_blocks")
