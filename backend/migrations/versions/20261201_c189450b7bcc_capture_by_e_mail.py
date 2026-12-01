"""Capture by e-mail: private addresses, the sender of a mailed capture, its files, receipts.

Revision ID: c189450b7bcc
Revises: df579cbc818e
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c189450b7bcc"
down_revision: str | Sequence[str] | None = "2a37d0f453d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capture_files",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("capture_id", sa.Uuid(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=127), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["capture_id"],
            ["captures.id"],
            name=op.f("fk_capture_files_capture_id_captures"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capture_files")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_capture_files_storage_key")),
    )
    op.create_index(
        op.f("ix_capture_files_capture_id"), "capture_files", ["capture_id"], unique=False
    )
    op.create_table(
        "capture_addresses",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(user_id IS NULL) <> (connection_id IS NULL)",
            name=op.f("ck_capture_addresses_one_owner"),
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name=op.f("fk_capture_addresses_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_capture_addresses_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capture_addresses")),
        sa.UniqueConstraint("connection_id", name=op.f("uq_capture_addresses_connection_id")),
        sa.UniqueConstraint("token", name=op.f("uq_capture_addresses_token")),
        sa.UniqueConstraint("user_id", name=op.f("uq_capture_addresses_user_id")),
    )
    op.create_table(
        "capture_receipts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("message_key", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_capture_receipts_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capture_receipts")),
        sa.UniqueConstraint(
            "owner_id", "message_key", name=op.f("uq_capture_receipts_owner_id_message_key")
        ),
    )
    op.add_column("captures", sa.Column("sender", sa.String(length=320), nullable=True))
    op.add_column("captures", sa.Column("message_id", sa.String(length=255), nullable=True))
    op.create_index(
        "uq_captures_owner_message",
        "captures",
        ["owner_id", "message_id"],
        unique=True,
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_captures_owner_message",
        table_name="captures",
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )
    op.drop_column("captures", "message_id")
    op.drop_column("captures", "sender")
    op.drop_table("capture_receipts")
    op.drop_table("capture_addresses")
    op.drop_index(op.f("ix_capture_files_capture_id"), table_name="capture_files")
    op.drop_table("capture_files")
