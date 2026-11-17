"""memory items, fact evidence and reports

Revision ID: memory
Revises: 0002
Create Date: 2026-11-17 00:56:46.771244

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "memory"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "source",
                "fact",
                "page",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(length=512), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("item_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("body_format", sa.String(length=16), server_default="markdown", nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("author_name", sa.String(length=255), nullable=True),
        sa.Column("author_external_id", sa.String(length=255), nullable=True),
        sa.Column("author_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "labels",
            postgresql.ARRAY(sa.String(length=120)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("parent_external_id", sa.String(length=512), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_token_id", sa.Uuid(), nullable=True),
        sa.Column("client_name", sa.String(length=120), nullable=True),
        sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "trash_reason",
            sa.Enum(
                "user",
                "source",
                name="trash_reason",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column(
            "origin",
            sa.Enum(
                "auto",
                "manual",
                name="origin",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column(
            "review_status",
            sa.Enum(
                "approved",
                "pending",
                "rejected",
                name="review_status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("verified_by_id", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "evidence_changed", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("evidence_lost", sa.Boolean(), server_default=sa.text("false"), nullable=False),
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
        sa.CheckConstraint(
            "(kind = 'fact') = (origin IS NOT NULL) "
            "AND (kind = 'fact') = (review_status IS NOT NULL)",
            name=op.f("ck_memory_items_fact_fields"),
        ),
        sa.CheckConstraint(
            "(trashed_at IS NULL) = (trash_reason IS NULL)",
            name=op.f("ck_memory_items_trash_fields"),
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"],
            ["users.id"],
            name=op.f("fk_memory_items_author_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_memory_items_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "parent_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_items_parent",
            ondelete="SET NULL (parent_id)",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_id"],
            ["users.id"],
            name=op.f("fk_memory_items_verified_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_memory_items_level",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_memory_items_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_items")),
        sa.UniqueConstraint(
            "connection_id", "external_id", name=op.f("uq_memory_items_connection_id_external_id")
        ),
        sa.UniqueConstraint("project_id", "id", name=op.f("uq_memory_items_project_id_id")),
    )
    op.create_index(op.f("ix_memory_items_parent_id"), "memory_items", ["parent_id"], unique=False)
    op.create_index(
        "ix_memory_items_pending_review",
        "memory_items",
        ["project_id"],
        unique=False,
        postgresql_where=sa.text("review_status = 'pending'"),
    )
    op.create_index(
        op.f("ix_memory_items_project_id_occurred_at_id"),
        "memory_items",
        ["project_id", "occurred_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_memory_items_trashed_at",
        "memory_items",
        ["trashed_at"],
        unique=False,
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.create_index(
        "ix_memory_items_unresolved_parent",
        "memory_items",
        ["connection_id", "parent_external_id"],
        unique=False,
        postgresql_where=sa.text("parent_id IS NULL AND parent_external_id IS NOT NULL"),
    )
    op.create_index(
        "uq_memory_items_ingest_external_id",
        "memory_items",
        ["project_id", "source_type", "created_by_user_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("connection_id IS NULL AND kind = 'source'"),
    )
    op.create_index(
        "uq_memory_items_page_external_id",
        "memory_items",
        ["external_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'page'"),
    )
    op.create_table(
        "memory_fact_evidence",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("fact_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("fact_id <> source_id", name=op.f("ck_memory_fact_evidence_not_itself")),
        sa.ForeignKeyConstraint(
            ["project_id", "fact_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_fact_evidence_fact",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "source_id"],
            ["memory_items.project_id", "memory_items.id"],
            name="fk_memory_fact_evidence_source",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_fact_evidence")),
        sa.UniqueConstraint(
            "fact_id", "source_id", name=op.f("uq_memory_fact_evidence_fact_id_source_id")
        ),
    )
    op.create_index(
        op.f("ix_memory_fact_evidence_source_id"),
        "memory_fact_evidence",
        ["source_id"],
        unique=False,
    )
    op.create_table(
        "memory_reports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("reporter_id", sa.Uuid(), nullable=True),
        sa.Column(
            "reason",
            sa.Enum(
                "wrong",
                "outdated",
                name="reason",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "resolved",
                "dismissed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column("resolved_by_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_reports_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_id"],
            ["users.id"],
            name=op.f("fk_memory_reports_reporter_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_id"],
            ["users.id"],
            name=op.f("fk_memory_reports_resolved_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_reports")),
    )
    op.create_index(op.f("ix_memory_reports_item_id"), "memory_reports", ["item_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_memory_reports_item_id"), table_name="memory_reports")
    op.drop_table("memory_reports")
    op.drop_index(op.f("ix_memory_fact_evidence_source_id"), table_name="memory_fact_evidence")
    op.drop_table("memory_fact_evidence")
    op.drop_index(
        "uq_memory_items_page_external_id",
        table_name="memory_items",
        postgresql_where=sa.text("kind = 'page'"),
    )
    op.drop_index(
        "uq_memory_items_ingest_external_id",
        table_name="memory_items",
        postgresql_where=sa.text("connection_id IS NULL AND kind = 'source'"),
    )
    op.drop_index(
        "ix_memory_items_unresolved_parent",
        table_name="memory_items",
        postgresql_where=sa.text("parent_id IS NULL AND parent_external_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_memory_items_trashed_at",
        table_name="memory_items",
        postgresql_where=sa.text("trashed_at IS NOT NULL"),
    )
    op.drop_index(op.f("ix_memory_items_project_id_occurred_at_id"), table_name="memory_items")
    op.drop_index(
        "ix_memory_items_pending_review",
        table_name="memory_items",
        postgresql_where=sa.text("review_status = 'pending'"),
    )
    op.drop_index(op.f("ix_memory_items_parent_id"), table_name="memory_items")
    op.drop_table("memory_items")
