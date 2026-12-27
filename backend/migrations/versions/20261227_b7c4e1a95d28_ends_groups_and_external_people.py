"""What the screens of groups, of ends and of external people keep.

Nobody's access changes: nobody is external and no end is told until somebody says so. On the
way back an external person would see the names of everybody, so they are suspended, and an
invitation of one stops working.

Revision ID: b7c4e1a95d28
Revises: d7f1b4c9a326
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7c4e1a95d28"
down_revision: str | Sequence[str] | None = "d7f1b4c9a326"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WITH_END = ("workspace_members", "project_members", "group_members")
_ADDED_BY = "fk_project_members_added_by_id_users"


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    # It can run again: the validation below commits what comes before it.
    _add("groups", sa.Column("title", sa.String(length=60), nullable=True))
    _add(
        "invites",
        sa.Column(
            "group_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    _add_external("invites")
    _add("project_members", sa.Column("added_by_id", sa.Uuid(), nullable=True))
    _add_constraint(
        "project_members",
        _ADDED_BY,
        "FOREIGN KEY (added_by_id) REFERENCES users (id) ON DELETE SET NULL",
    )
    # The members of the workspace last: every request reads them.
    for table in reversed(WITH_END):
        _add(table, sa.Column("told_end", sa.DateTime(timezone=True), nullable=True))
    _add_external("workspace_members")
    # The rows there are read without keeping anybody from writing.
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE project_members VALIDATE CONSTRAINT {_ADDED_BY}")
        for table in ("invites", "workspace_members"):
            op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT ck_{table}_external_is_limited")


def _add(table: str, column: sa.Column) -> None:
    op.add_column(table, column, if_not_exists=True)


def _add_constraint(table: str, name: str, rule: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} {rule} NOT VALID")


def _add_external(table: str) -> None:
    _add(
        table,
        sa.Column("is_external", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    _add_constraint(
        table, f"ck_{table}_external_is_limited", "CHECK (NOT (is_external AND all_projects))"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("UPDATE workspace_members SET status = 'suspended' WHERE is_external")
    op.execute(
        "UPDATE invites SET expires_at = now() "
        "WHERE is_external AND accepted_at IS NULL AND expires_at > now()"
    )
    op.drop_column("invites", "group_ids")
    for table in ("invites", "workspace_members"):
        op.drop_constraint(op.f(f"ck_{table}_external_is_limited"), table)
        op.drop_column(table, "is_external")
    op.drop_column("project_members", "added_by_id")
    for table in WITH_END:
        op.drop_column(table, "told_end")
    op.drop_column("groups", "title")
