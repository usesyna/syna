"""The groups mentioned together become groups, with the ids the messages know them by.

Who is no longer in the workspace, or is a guest there, was in a group in name only, and is
not carried over.

Revision ID: c3f9a6e07b52
Revises: b2e8f5d96a41
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3f9a6e07b52"
down_revision: str | Sequence[str] | None = "b2e8f5d96a41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute(
        "INSERT INTO groups (id, workspace_id, name, created_at) "
        "SELECT id, workspace_id, name, created_at FROM mention_groups"
    )
    op.execute(
        """
        INSERT INTO group_members (workspace_id, group_id, user_id, position)
        SELECT mention_groups.workspace_id, mention_groups.id, person.id, min(person.place) - 1
        FROM mention_groups
        CROSS JOIN LATERAL unnest(member_ids) WITH ORDINALITY AS person(id, place)
        JOIN workspace_members ON workspace_members.workspace_id = mention_groups.workspace_id
                              AND workspace_members.user_id = person.id
                              AND workspace_members.role <> 'guest'
        GROUP BY mention_groups.workspace_id, mention_groups.id, person.id
        """
    )
    op.drop_table("mention_groups")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "mention_groups",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column(
            "member_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_mention_groups_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mention_groups")),
        sa.UniqueConstraint(
            "workspace_id", "name", name=op.f("uq_mention_groups_workspace_id_name")
        ),
    )
    op.execute(
        """
        INSERT INTO mention_groups (id, workspace_id, name, created_at, member_ids)
        SELECT id, workspace_id, name, created_at,
               ARRAY(SELECT user_id FROM group_members WHERE group_id = groups.id
                     AND (ends_at IS NULL OR ends_at > now()) ORDER BY position, id)
        FROM groups
        """
    )
