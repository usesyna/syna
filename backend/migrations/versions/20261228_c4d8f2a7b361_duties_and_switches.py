"""The duties of the people who share the administration, and what they may do in groups.

Nobody has a duty until an owner gives one, and who may do what is in the settings of a
workspace, which say nothing yet: everybody can do what they could. On the way back the
duties are gone, what a setting said about groups is left to admins, and the other choices of
who may do what no longer hold.

Revision ID: c4d8f2a7b361
Revises: b7c4e1a95d28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4d8f2a7b361"
down_revision: str | Sequence[str] | None = "b7c4e1a95d28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column(
        "groups",
        sa.Column(
            "people_duty_adds", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    # Last: every request reads them.
    op.add_column(
        "workspace_members",
        sa.Column(
            "duties",
            postgresql.ARRAY(sa.String(length=16)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    for name in ("public_links", "guests"):
        op.execute(
            f"UPDATE workspaces SET settings = jsonb_set(settings, '{{{name}}}', '\"admins\"') "
            f"WHERE settings->>'{name}' = 'groups'"
        )
    op.execute(
        "UPDATE workspaces SET settings = settings - ARRAY['create_projects', 'export', "
        "'personal_sources', 'connect_apps', 'create_agents', 'allowed_groups', 'kept']"
    )
    op.drop_column("groups", "people_duty_adds")
    op.drop_column("workspace_members", "duties")
