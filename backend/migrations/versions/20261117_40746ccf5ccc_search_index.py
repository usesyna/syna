"""search index

Revision ID: 40746ccf5ccc
Revises: 40426b3cf5b9
Create Date: 2026-11-17 01:49:36.889135

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "40746ccf5ccc"
down_revision: str | Sequence[str] | None = "40426b3cf5b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class _Vector(sa.types.UserDefinedType):
    """A pgvector ``vector`` without dimensions: one column for every embedding model."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "VECTOR"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.create_table(
        "memory_chunks",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=False),
        sa.Column("embedding", _Vector(), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_memory_chunks_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_chunks")),
    )
    # Approximate search for the default dimensions; other sizes are searched exactly.
    op.execute(
        "CREATE INDEX ix_memory_chunks_embedding_hnsw ON memory_chunks "
        "USING hnsw ((embedding::vector(1536)) vector_cosine_ops) "
        "WHERE embedding_dimensions = 1536"
    )
    op.create_index(op.f("ix_memory_chunks_item_id"), "memory_chunks", ["item_id"], unique=False)
    op.create_index(
        "ix_memory_chunks_search_vector",
        "memory_chunks",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "search_indexed_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column(
            "embedding_state",
            sa.Enum(
                "pending",
                "embedded",
                "not_configured",
                "above_ceiling",
                "failed",
                name="embedding_state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column(
            "embedding_requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("embedding_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("embedding_error", sa.Text(), nullable=True),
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
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_search_indexed_items_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_indexed_items")),
        sa.UniqueConstraint("item_id", name=op.f("uq_search_indexed_items_item_id")),
    )
    op.create_index(
        "ix_search_indexed_items_embedding_backlog",
        "search_indexed_items",
        ["embedding_state", "embedding_requested_at"],
        unique=False,
        postgresql_where=sa.text("embedding_state IN ('pending', 'failed')"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_search_indexed_items_embedding_backlog",
        table_name="search_indexed_items",
        postgresql_where=sa.text("embedding_state IN ('pending', 'failed')"),
    )
    op.drop_table("search_indexed_items")
    op.drop_index(
        "ix_memory_chunks_search_vector", table_name="memory_chunks", postgresql_using="gin"
    )
    op.drop_index(op.f("ix_memory_chunks_item_id"), table_name="memory_chunks")
    op.drop_index("ix_memory_chunks_embedding_hnsw", table_name="memory_chunks")
    op.drop_table("memory_chunks")
    op.execute("DROP EXTENSION IF EXISTS unaccent")
