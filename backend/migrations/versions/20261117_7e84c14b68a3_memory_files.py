"""Memory files: the file behind a memory item and its text extraction state.

Revision ID: 7e84c14b68a3
Revises: 40426b3cf5b9
Create Date: 2026-11-17 01:48:56.965407

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7e84c14b68a3"
down_revision: str | Sequence[str] | None = "40426b3cf5b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_files",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("attachment_id", sa.Uuid(), nullable=True),
        sa.Column("file_type", sa.String(length=16), nullable=False),
        sa.Column(
            "extraction_state",
            sa.Enum(
                "queued",
                "done",
                "no_text",
                "unsupported",
                "too_large",
                "failed",
                name="extraction_state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("extraction_detail", sa.Text(), nullable=True),
        sa.Column(
            "extraction_requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["attachments.id"],
            name=op.f("fk_memory_files_attachment_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_files_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_files")),
        sa.UniqueConstraint("item_id", name=op.f("uq_memory_files_item_id")),
    )
    op.create_index(
        op.f("ix_memory_files_attachment_id"), "memory_files", ["attachment_id"], unique=False
    )
    op.create_index(
        "ix_memory_files_queued",
        "memory_files",
        ["extraction_requested_at"],
        unique=False,
        postgresql_where=sa.text("extraction_state = 'queued'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_memory_files_queued",
        table_name="memory_files",
        postgresql_where=sa.text("extraction_state = 'queued'"),
    )
    op.drop_index(op.f("ix_memory_files_attachment_id"), table_name="memory_files")
    op.drop_table("memory_files")
