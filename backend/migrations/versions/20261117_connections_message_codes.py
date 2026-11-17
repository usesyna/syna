"""connections: codes and values next to the sentences of problems, runs and deliveries

Revision ID: connections_message_codes
Revises: a78e9cc7c3e6
Create Date: 2026-11-17 14:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "connections_message_codes"
down_revision: str | Sequence[str] | None = "a78e9cc7c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _params(name: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text("'{}'::jsonb"),
        nullable=False,
    )


def upgrade() -> None:
    op.add_column("connections", sa.Column("state_message_code", sa.String(64), nullable=True))
    op.add_column("connections", sa.Column("error_message_code", sa.String(64), nullable=True))
    op.add_column("connections", sa.Column("error_fix_code", sa.String(64), nullable=True))
    op.add_column("connections", _params("error_params"))
    op.add_column("connection_runs", sa.Column("message_code", sa.String(64), nullable=True))
    op.add_column("connection_runs", _params("message_params"))
    op.add_column("connection_deliveries", sa.Column("message_code", sa.String(64), nullable=True))
    op.add_column("connection_deliveries", _params("message_params"))


def downgrade() -> None:
    op.drop_column("connection_deliveries", "message_params")
    op.drop_column("connection_deliveries", "message_code")
    op.drop_column("connection_runs", "message_params")
    op.drop_column("connection_runs", "message_code")
    op.drop_column("connections", "error_params")
    op.drop_column("connections", "error_fix_code")
    op.drop_column("connections", "error_message_code")
    op.drop_column("connections", "state_message_code")
