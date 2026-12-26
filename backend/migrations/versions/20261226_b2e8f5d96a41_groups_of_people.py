"""Groups of people, who is in them and the projects they open.

Revision ID: b2e8f5d96a41
Revises: a1d7e4c85f30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2e8f5d96a41"
down_revision: str | Sequence[str] | None = "a1d7e4c85f30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "('owner', 'admin', 'editor', 'viewer', 'guest')"


def _own_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
    ]


def _origin() -> sa.Column:
    return sa.Column(
        "origin", sa.String(length=16), server_default=sa.text("'syna'"), nullable=False
    )


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "groups",
        *_own_columns(),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=True),
        sa.Column("clearance_rank", sa.Integer(), nullable=True),
        _origin(),
        sa.Column("external_id", sa.String(length=255), nullable=True),
        sa.CheckConstraint(f"role IN {ROLES}", name=op.f("ck_groups_role")),
        sa.CheckConstraint("role IN ('editor', 'viewer')", name=op.f("ck_groups_role_not_admin")),
        sa.CheckConstraint("origin IN ('syna', 'company')", name=op.f("ck_groups_origin")),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_groups_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_groups_clearance_level",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_groups")),
        sa.UniqueConstraint("workspace_id", "name", name=op.f("uq_groups_workspace_id_name")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_groups_workspace_id_id")),
    )
    op.create_index(
        "uq_groups_external_id",
        "groups",
        ["workspace_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )
    op.create_table(
        "group_members",
        *_own_columns(),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_responsible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("added_by_id", sa.Uuid(), nullable=True),
        _origin(),
        sa.CheckConstraint("origin IN ('syna', 'company')", name=op.f("ck_group_members_origin")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "group_id"],
            ["groups.workspace_id", "groups.id"],
            name="fk_group_members_group",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_group_members_workspace_member",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["added_by_id"],
            ["users.id"],
            name=op.f("fk_group_members_added_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_members")),
        sa.UniqueConstraint("group_id", "user_id", name=op.f("uq_group_members_group_id_user_id")),
    )
    op.create_index(
        op.f("ix_group_members_workspace_id_user_id"), "group_members", ["workspace_id", "user_id"]
    )
    op.create_table(
        "group_projects",
        *_own_columns(),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.CheckConstraint(f"role IN {ROLES}", name=op.f("ck_group_projects_role")),
        sa.CheckConstraint(
            "role IN ('admin', 'editor', 'viewer')", name=op.f("ck_group_projects_role_in_project")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "group_id"],
            ["groups.workspace_id", "groups.id"],
            name="fk_group_projects_group",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_group_projects_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_projects")),
        sa.UniqueConstraint(
            "group_id", "project_id", name=op.f("uq_group_projects_group_id_project_id")
        ),
    )
    op.create_index(
        op.f("ix_group_projects_workspace_id_project_id"),
        "group_projects",
        ["workspace_id", "project_id"],
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_table("group_projects")
    op.drop_table("group_members")
    op.drop_table("groups")
