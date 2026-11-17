"""Capture: the personal inbox of quick captures and capture tokens.

Revision ID: 0dd93dfb6f95
Revises: fb0df97522c3
Create Date: 2026-11-17 02:57:38.598873

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0dd93dfb6f95"
down_revision: str | Sequence[str] | None = "fb0df97522c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capture_tokens",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_capture_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capture_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_capture_tokens_token_hash")),
    )
    op.create_index(op.f("ix_capture_tokens_user_id"), "capture_tokens", ["user_id"], unique=False)
    op.create_table(
        "captures",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("selection", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("client_name", sa.String(length=120), nullable=True),
        sa.Column(
            "fetch_state",
            sa.Enum(
                "pending",
                "done",
                "failed",
                name="fetch_state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("fetch_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.Column("page_title", sa.Text(), nullable=True),
        sa.Column("page_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_captures_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_captures")),
    )
    op.create_index(
        "ix_captures_fetch_pending",
        "captures",
        ["fetch_requested_at"],
        unique=False,
        postgresql_where=sa.text("fetch_state = 'pending'"),
    )
    op.create_index(
        op.f("ix_captures_owner_id_created_at"),
        "captures",
        ["owner_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_captures_owner_id_created_at"), table_name="captures")
    op.drop_index(
        "ix_captures_fetch_pending",
        table_name="captures",
        postgresql_where=sa.text("fetch_state = 'pending'"),
    )
    op.drop_table("captures")
    op.drop_index(op.f("ix_capture_tokens_user_id"), table_name="capture_tokens")
    op.drop_table("capture_tokens")
