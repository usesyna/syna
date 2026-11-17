"""notification centre

Revision ID: c5e2d8a91f04
Revises: b41a39767e29
Create Date: 2026-11-17 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e2d8a91f04"
down_revision: str | Sequence[str] | None = "b41a39767e29"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Kinds are registered by the domains: no fixed list in the database.
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.alter_column(
        "notifications",
        "kind",
        existing_type=sa.String(length=16),
        type_=sa.String(length=40),
        existing_nullable=False,
    )
    op.alter_column("notifications", "conversation_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column("notifications", "message_id", existing_type=sa.Uuid(), nullable=True)
    for name in ("source_type", "target_type"):
        op.add_column("notifications", sa.Column(name, sa.String(length=32), nullable=True))
    for name in ("source_id", "target_id", "thread_id"):
        op.add_column("notifications", sa.Column(name, sa.Uuid(), nullable=True))
    op.add_column(
        "notifications", sa.Column("emailed_at", sa.DateTime(timezone=True), nullable=True)
    )
    # What exists is about messages; none of it is sent by e-mail afterwards.
    op.execute(
        "UPDATE notifications SET source_type = 'conversation', source_id = conversation_id, "
        "target_type = 'message', target_id = message_id, emailed_at = now(), "
        "thread_id = (SELECT thread_root_id FROM messages WHERE messages.id = message_id)"
    )
    for name in ("source_type", "source_id", "target_type", "target_id"):
        op.alter_column("notifications", name, nullable=False)
    op.create_unique_constraint(
        op.f("uq_notifications_user_id_kind_target_type_target_id"),
        "notifications",
        ["user_id", "kind", "target_type", "target_id"],
    )
    op.create_index(
        "ix_notifications_unread_source",
        "notifications",
        ["user_id", "source_type", "source_id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_index(
        op.f("ix_notifications_source_id"), "notifications", ["source_id"], unique=False
    )
    op.create_index(
        op.f("ix_notifications_thread_id"),
        "notifications",
        ["thread_id"],
        unique=False,
        postgresql_where=sa.text("thread_id IS NOT NULL"),
    )
    op.create_index(
        "ix_notifications_email_pending",
        "notifications",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("emailed_at IS NULL AND read_at IS NULL"),
    )

    op.add_column(
        "conversation_members",
        sa.Column("muted_until", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "notification_settings",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("email_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "email_delay_minutes", sa.Integer(), server_default=sa.text("10"), nullable=False
        ),
        sa.Column("push_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("message_text", sa.String(length=16), nullable=True),
        sa.Column("quiet_from", sa.Time(), nullable=True),
        sa.Column("quiet_until", sa.Time(), nullable=True),
        sa.Column("time_zone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True),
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
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notification_settings_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_settings")),
        sa.UniqueConstraint("user_id", name=op.f("uq_notification_settings_user_id")),
    )


def downgrade() -> None:
    op.drop_table("notification_settings")
    op.drop_column("conversation_members", "muted_until")
    op.execute("DELETE FROM notifications WHERE message_id IS NULL")
    op.drop_index("ix_notifications_email_pending", table_name="notifications")
    op.drop_index(op.f("ix_notifications_thread_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_source_id"), table_name="notifications")
    op.drop_index("ix_notifications_unread_source", table_name="notifications")
    op.drop_constraint(
        op.f("uq_notifications_user_id_kind_target_type_target_id"),
        "notifications",
        type_="unique",
    )
    for name in ("emailed_at", "thread_id", "target_id", "source_id", "target_type", "source_type"):
        op.drop_column("notifications", name)
    op.alter_column("notifications", "message_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("notifications", "conversation_id", existing_type=sa.Uuid(), nullable=False)
    op.execute(
        "DELETE FROM notifications "
        "WHERE kind NOT IN ('mention', 'direct_message', 'thread_reply', 'message')"
    )
    op.alter_column(
        "notifications",
        "kind",
        existing_type=sa.String(length=40),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.create_check_constraint(
        op.f("ck_notifications_kind"),
        "notifications",
        "kind IN ('mention', 'direct_message', 'thread_reply', 'message')",
    )
