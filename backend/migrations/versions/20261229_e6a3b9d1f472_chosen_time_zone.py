"""Whether a person chose the time zone of their notifications.

UTC is what is there before anybody chooses, so a choice of UTC could not be told from none.
Any other one was chosen; who has UTC is taken as not having chosen, as until now.

Revision ID: e6a3b9d1f472
Revises: c4d8f2a7b361
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e6a3b9d1f472"
down_revision: str | Sequence[str] | None = "c4d8f2a7b361"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "notification_settings",
        sa.Column(
            "time_zone_chosen", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.execute("UPDATE notification_settings SET time_zone_chosen = true WHERE time_zone <> 'UTC'")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_column("notification_settings", "time_zone_chosen")
