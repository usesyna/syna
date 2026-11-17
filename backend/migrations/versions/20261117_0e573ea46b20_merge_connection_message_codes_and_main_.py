"""merge connection message codes and main heads

Revision ID: 0e573ea46b20
Revises: 7d2bfd0e0d87, connections_message_codes
Create Date: 2026-11-17 13:28:57.486519

"""

from collections.abc import Sequence

revision: str = "0e573ea46b20"
down_revision: str | Sequence[str] | None = ("7d2bfd0e0d87", "connections_message_codes")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
