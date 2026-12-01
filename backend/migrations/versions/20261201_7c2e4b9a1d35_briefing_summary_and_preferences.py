"""Keep the daily summary of the Home briefing and the briefing preferences.

Revision ID: 7c2e4b9a1d35
Revises: 58a933f8ae43
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7c2e4b9a1d35"
down_revision: str | Sequence[str] | None = "58a933f8ae43"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "briefing_summaries",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column(
            "sentences",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_briefing_summaries_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_briefing_summaries")),
        sa.UniqueConstraint(
            "user_id", "day", "language", name=op.f("uq_briefing_summaries_user_id_day_language")
        ),
    )
    op.add_column(
        "notification_settings",
        sa.Column("briefing_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "notification_settings",
        sa.Column(
            "briefing_hidden_projects",
            sa.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_settings", "briefing_hidden_projects")
    op.drop_column("notification_settings", "briefing_enabled")
    op.drop_table("briefing_summaries")
