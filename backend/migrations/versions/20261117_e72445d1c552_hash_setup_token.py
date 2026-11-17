"""hash setup token

Revision ID: e72445d1c552
Revises: defe582ca270
Create Date: 2026-11-17 02:03:43.033743

"""

from collections.abc import Sequence

from alembic import op

revision: str = "e72445d1c552"
down_revision: str | Sequence[str] | None = "defe582ca270"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # An API of the new version that started before this migration already stored a
    # hash of its own: the plain token is then simply dropped.
    op.execute(
        """
        DELETE FROM instance_settings
        WHERE key = 'setup_token'
          AND EXISTS (SELECT 1 FROM instance_settings WHERE key = 'setup_token_hash')
        """
    )
    # A generated setup token was stored in plain text: keep only its hash.
    op.execute(
        """
        UPDATE instance_settings
        SET key = 'setup_token_hash',
            value = to_jsonb(encode(sha256(convert_to(value #>> '{}', 'UTF8')), 'hex'))
        WHERE key = 'setup_token'
        """
    )


def downgrade() -> None:
    # The plain token cannot be recovered: `syna admin setup-token` makes a new one.
    op.execute("DELETE FROM instance_settings WHERE key = 'setup_token_hash'")
