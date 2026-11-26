"""record the agent and upload batch of attachments

The access token and client of a file in memory come from its memory item. The
files of a project already stored are grouped into batches per uploader (the
token, else the person): a file uploaded within 90 seconds of the previous one
joins its batch, and a batch is named after its first file.

Revision ID: 411b134a5ad6
Revises: 8e4dbf105a43
Create Date: 2026-11-26 10:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "411b134a5ad6"
down_revision: str | Sequence[str] | None = "8e4dbf105a43"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attachments", sa.Column("created_by_token_id", sa.Uuid(), nullable=True))
    op.add_column("attachments", sa.Column("client_name", sa.String(length=120), nullable=True))
    op.add_column("attachments", sa.Column("upload_batch_id", sa.Uuid(), nullable=True))
    op.execute("""
        UPDATE attachments a
        SET created_by_token_id = mi.created_by_token_id, client_name = mi.client_name
        FROM memory_files mf JOIN memory_items mi ON mi.id = mf.item_id
        WHERE mf.attachment_id = a.id
    """)
    op.execute("""
        WITH ordered AS (
            SELECT id, project_id, created_at,
                coalesce(created_by_token_id, created_by_id) AS uploader,
                lag(created_at) OVER (
                    PARTITION BY project_id, coalesce(created_by_token_id, created_by_id)
                    ORDER BY created_at, id
                ) AS previous
            FROM attachments
            WHERE purpose IN ('memory_file', 'page', 'import_asset')
        ), numbered AS (
            SELECT id, project_id, uploader, created_at,
                sum(
                    CASE WHEN previous IS NULL OR created_at - previous > interval '90 seconds'
                    THEN 1 ELSE 0 END
                ) OVER (PARTITION BY project_id, uploader ORDER BY created_at, id) AS batch
            FROM ordered
        ), batches AS (
            SELECT id, first_value(id) OVER (
                PARTITION BY project_id, uploader, batch ORDER BY created_at, id
            ) AS batch_id
            FROM numbered
        )
        UPDATE attachments a SET upload_batch_id = batches.batch_id
        FROM batches WHERE batches.id = a.id
    """)
    op.create_index(
        op.f("ix_attachments_upload_batch_id"),
        "attachments",
        ["upload_batch_id"],
        unique=False,
        postgresql_where=sa.text("upload_batch_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_attachments_upload_batch_id"),
        table_name="attachments",
        postgresql_where=sa.text("upload_batch_id IS NOT NULL"),
    )
    op.drop_column("attachments", "upload_batch_id")
    op.drop_column("attachments", "client_name")
    op.drop_column("attachments", "created_by_token_id")
