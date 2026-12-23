"""Transcripts of voice messages.

Revision ID: b81d4e6f9c02
Revises: a3f7c1d85e24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b81d4e6f9c02"
down_revision: str | Sequence[str] | None = "a3f7c1d85e24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("message_attachments", sa.Column("transcript", sa.Text(), nullable=True))
    op.add_column(
        "message_attachments", sa.Column("transcript_state", sa.String(length=16), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_message_attachments_transcript_state"),
        "message_attachments",
        "transcript_state IN ('pending', 'done', 'failed')",
    )
    op.drop_constraint(op.f("ck_llm_usage_operation"), "llm_usage", type_="check")
    op.create_check_constraint(
        op.f("ck_llm_usage_operation"),
        "llm_usage",
        "operation IN ('completion', 'embedding', 'tool', 'transcription')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM llm_usage WHERE operation = 'transcription'")
    op.drop_constraint(op.f("ck_llm_usage_operation"), "llm_usage", type_="check")
    op.create_check_constraint(
        op.f("ck_llm_usage_operation"),
        "llm_usage",
        "operation IN ('completion', 'embedding', 'tool')",
    )
    op.drop_constraint(
        op.f("ck_message_attachments_transcript_state"), "message_attachments", type_="check"
    )
    op.drop_column("message_attachments", "transcript_state")
    op.drop_column("message_attachments", "transcript")
