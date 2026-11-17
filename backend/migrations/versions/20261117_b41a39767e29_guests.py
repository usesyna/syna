"""guests

Revision ID: b41a39767e29
Revises: a9322abc37e3
Create Date: 2026-11-17 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b41a39767e29"
down_revision: str | Sequence[str] | None = "a9322abc37e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WITH_GUEST = "role IN ('owner', 'admin', 'editor', 'viewer', 'guest')"
_WITHOUT_GUEST = "role IN ('owner', 'admin', 'editor', 'viewer')"


def upgrade() -> None:
    for table in ("workspace_members", "invites"):
        op.drop_constraint(op.f(f"ck_{table}_role"), table, type_="check")
        op.create_check_constraint(op.f(f"ck_{table}_role"), table, _WITH_GUEST)
    op.add_column(
        "invites",
        sa.Column(
            "conversation_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("invites", "conversation_ids")
    op.execute("DELETE FROM invites WHERE role = 'guest'")
    op.execute("DELETE FROM workspace_members WHERE role = 'guest'")
    for table in ("workspace_members", "invites"):
        op.drop_constraint(op.f(f"ck_{table}_role"), table, type_="check")
        op.create_check_constraint(op.f(f"ck_{table}_role"), table, _WITHOUT_GUEST)
