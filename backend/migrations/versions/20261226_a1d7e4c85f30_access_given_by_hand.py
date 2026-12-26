"""What was given to a person by hand, beside the access that counts.

Everybody keeps the access they have: until now it was all given by hand. On the way back
what groups gave goes, and so does what had an end, which could no longer come: nobody reads
more than before, somebody may read less.

Revision ID: a1d7e4c85f30
Revises: e7a3c5d81f26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1d7e4c85f30"
down_revision: str | Sequence[str] | None = "e7a3c5d81f26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "('owner', 'admin', 'editor', 'viewer', 'guest')"
TABLES = ("workspace_members", "project_members")


def _end(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _constraint(table: str, name: str, definition: str) -> None:
    """Added without reading the rows: ``upgrade`` validates it later, holding nobody back."""
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition} NOT VALID")


_FILL = (
    "UPDATE workspace_members SET given_role = role, given_clearance_rank = clearance_rank "
    "WHERE (given_role, given_clearance_rank) IS DISTINCT FROM (role, clearance_rank)",
    "UPDATE project_members SET given_role = role WHERE given_role IS DISTINCT FROM role",
)

_CONSTRAINTS = (
    *((table, f"ck_{table}_given_role", f"CHECK (given_role IN {ROLES})") for table in TABLES),
    (
        "workspace_members",
        "fk_workspace_members_given_clearance_level",
        "FOREIGN KEY (workspace_id, given_clearance_rank) "
        "REFERENCES confidentiality_levels (workspace_id, rank)",
    ),
    (
        "project_members",
        "ck_project_members_given_role_not_owner",
        "CHECK (given_role <> 'owner')",
    ),
    (
        "project_members",
        "ck_project_members_given_by_hand",
        "CHECK (by_hand OR (given_role IS NULL AND ends_at IS NULL))",
    ),
)


def _saved() -> None:
    """Commit what is done, so that its locks end. Every step can run again."""
    with op.get_context().autocommit_block():
        pass


def upgrade() -> None:
    _saved()
    for table in TABLES:
        op.execute("SET LOCAL lock_timeout = '2s'")
        given = [sa.Column("given_role", sa.String(length=16), nullable=True)]
        if table == "workspace_members":
            given.append(sa.Column("given_clearance_rank", sa.Integer(), nullable=True))
        else:
            given.append(
                sa.Column("by_hand", sa.Boolean(), server_default=sa.text("true"), nullable=False)
            )
        for column in (*given, _end("ends_at"), _end("valid_until")):
            op.add_column(table, column, if_not_exists=True)
        for of, name, definition in _CONSTRAINTS:
            if of == table:
                _constraint(table, name, definition)
        _saved()
    with op.get_context().autocommit_block():
        for fill in _FILL:
            op.execute(fill)
        for table, name, _ in _CONSTRAINTS:
            op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
        for table in TABLES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS ix_{table}_valid_until")
            op.execute(
                f"CREATE INDEX CONCURRENTLY ix_{table}_valid_until ON {table} (valid_until) "
                "WHERE valid_until IS NOT NULL"
            )
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Who joined or was changed meanwhile.
    op.execute("LOCK TABLE workspace_members, project_members IN SHARE ROW EXCLUSIVE MODE")
    for fill in _FILL:
        op.execute(fill)
    op.alter_column("workspace_members", "given_role", nullable=False)
    op.alter_column("workspace_members", "given_clearance_rank", nullable=False)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("UPDATE workspace_members SET status = 'suspended' WHERE ends_at IS NOT NULL")
    # Without its row a person reads an open project with their role in the workspace: the
    # row that says they only read stays.
    op.execute(
        """
        DELETE FROM project_members USING workspace_members, projects
        WHERE workspace_members.workspace_id = project_members.workspace_id
          AND workspace_members.user_id = project_members.user_id
          AND projects.id = project_members.project_id
          AND (NOT project_members.by_hand
               OR project_members.ends_at IS NOT NULL
                  AND NOT (project_members.given_role IS NOT DISTINCT FROM 'viewer'
                           AND projects.visibility = 'workspace'
                           AND workspace_members.all_projects))
        """
    )
    op.execute(
        "UPDATE workspace_members SET role = given_role, clearance_rank = given_clearance_rank "
        "WHERE role <> given_role OR clearance_rank <> given_clearance_rank"
    )
    op.execute(
        "UPDATE project_members SET role = given_role WHERE role IS DISTINCT FROM given_role"
    )
    op.drop_column("project_members", "by_hand")
    op.drop_column("workspace_members", "given_clearance_rank")
    for table in TABLES:
        for column in ("valid_until", "ends_at", "given_role"):
            op.drop_column(table, column)
