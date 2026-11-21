"""confirm claude code installations

Revision ID: 65974e984b0c
Revises: 7f4734daeed5
Create Date: 2026-11-21 13:10:31.489813

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "65974e984b0c"
down_revision: str | Sequence[str] | None = "7f4734daeed5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("claude_code_bindings", sa.Column("installation_id", sa.Uuid(), nullable=True))
    op.execute("UPDATE claude_code_bindings SET installation_id = id")


def downgrade() -> None:
    op.execute(
        "UPDATE personal_access_tokens SET expires_at = clock_timestamp() "
        "WHERE id IN (SELECT token_id FROM claude_code_bindings WHERE installation_id IS NULL)"
    )
    op.drop_column("claude_code_bindings", "installation_id")
