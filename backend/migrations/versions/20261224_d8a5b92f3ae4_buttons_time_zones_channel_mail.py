"""Buttons under messages of bots, the time zone of people, and mail into a channel.

Revision ID: d8a5b92f3ae4
Revises: c7f4a81e29d3
"""

import secrets
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8a5b92f3ae4"
down_revision: str | Sequence[str] | None = "c7f4a81e29d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# As syna.capture.mail makes them.
ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
LENGTH = 24


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("buttons", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("users", sa.Column("time_zone", sa.String(length=64), nullable=True))
    op.add_column("incoming_webhooks", sa.Column("mail_token", sa.String(length=64), nullable=True))
    connection = op.get_bind()
    hooks = sa.table("incoming_webhooks", sa.column("id"), sa.column("mail_token"))
    for (hook_id,) in connection.execute(sa.select(hooks.c.id)).all():
        token = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
        connection.execute(sa.update(hooks).where(hooks.c.id == hook_id).values(mail_token=token))
    op.alter_column("incoming_webhooks", "mail_token", nullable=False)
    op.create_unique_constraint(
        op.f("uq_incoming_webhooks_mail_token"), "incoming_webhooks", ["mail_token"]
    )


def downgrade() -> None:
    op.drop_column("incoming_webhooks", "mail_token")
    op.drop_column("users", "time_zone")
    op.drop_column("messages", "buttons")
