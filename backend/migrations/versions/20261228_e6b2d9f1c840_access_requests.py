"""The requests of people who could not open something.

Revision ID: e6b2d9f1c840
Revises: e6a3b9d1f472
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e6b2d9f1c840"
down_revision: str | Sequence[str] | None = "e6a3b9d1f472"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("project", "page", "whiteboard", "memory_item", "conversation")
_STATUSES = ("open", "approved", "declined", "closed")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "access_requests",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'open'"), nullable=False),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(_one_of("kind", _KINDS), name=op.f("ck_access_requests_kind")),
        sa.CheckConstraint(_one_of("status", _STATUSES), name=op.f("ck_access_requests_status")),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_access_requests_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_requests")),
    )
    # The table is new and empty: its indexes make nobody wait.
    op.create_index(
        op.f("ix_access_requests_workspace_id_user_id"),
        "access_requests",
        ["workspace_id", "user_id"],
    )
    op.create_index(
        op.f("ix_access_requests_kind_target_id"), "access_requests", ["kind", "target_id"]
    )
    op.create_index(
        "uq_access_requests_open",
        "access_requests",
        ["user_id", "kind", "target_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    # Last, so that the memberships are held for a moment only.
    op.create_foreign_key(
        "fk_access_requests_workspace_member",
        "access_requests",
        "workspace_members",
        ["workspace_id", "user_id"],
        ["workspace_id", "user_id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("DELETE FROM notifications WHERE source_type = 'access_request'")
    op.drop_table("access_requests")
