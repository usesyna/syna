"""What people report to who manages the workspace.

Revision ID: 5c3f8b0e6d42
Revises: 2a9d4e7c1b38
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "5c3f8b0e6d42"
down_revision: str | Sequence[str] | None = "2a9d4e7c1b38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("message", "comment", "page", "person")
_REASONS = ("spam", "harassment", "dangerous", "other")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "content_reports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("reporter_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("reported_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("copy", JSONB(none_as_null=True), nullable=True),
        sa.Column("is_copied", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("closed_by_id", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(_one_of("kind", _KINDS), name=op.f("ck_content_reports_kind")),
        sa.CheckConstraint(_one_of("reason", _REASONS), name=op.f("ck_content_reports_reason")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_reports")),
    )
    # The table is new and empty: its indexes make nobody wait.
    op.create_index(
        op.f("ix_content_reports_workspace_id_created_at"),
        "content_reports",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "uq_content_reports_open",
        "content_reports",
        ["reporter_id", "kind", "target_id"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    # Last, so that the accounts and the workspaces are held for a moment only.
    op.create_foreign_key(
        op.f("fk_content_reports_workspace_id_workspaces"),
        "content_reports",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )
    for column in ("reporter_id", "reported_id", "closed_by_id"):
        op.create_foreign_key(
            op.f(f"fk_content_reports_{column}_users"),
            "content_reports",
            "users",
            [column],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("DELETE FROM notifications WHERE source_type = 'report'")
    op.drop_table("content_reports")
