"""The history of Slack brought in from its export.

``messages.import_id`` is new and empty: the constraint is validated apart and the index
built concurrently, so messages are read and written meanwhile.

Revision ID: a4e8b1c93d27
Revises: a9e0c4d17b52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a4e8b1c93d27"
down_revision: str | Sequence[str] | None = "a9e0c4d17b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK = "fk_messages_import_id_slack_imports"
_INDEX = "ix_messages_import_id"
_STATES = (
    "analyzing",
    "analyzed",
    "running",
    "done",
    "failed",
    "removing",
    "removed",
    "remove_failed",
    "cancelled",
)


def _jsonb(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=nullable)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Every step can run again: the last ones commit what comes before them.
    op.create_table(
        "slack_imports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("archive_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column(
            "state_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        _jsonb("analysis", nullable=True),
        _jsonb("choices"),
        _jsonb("targets"),
        _jsonb("progress", nullable=True),
        _jsonb("report"),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "state IN (" + ", ".join(f"'{state}'" for state in _STATES) + ")",
            name=op.f("ck_slack_imports_state"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_slack_imports_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_slack_imports_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["archive_id"],
            ["attachments.id"],
            name=op.f("fk_slack_imports_archive_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slack_imports")),
        if_not_exists=True,
    )
    for columns in (["workspace_id", "created_at"], ["state", "state_changed_at"]):
        op.create_index(
            f"ix_slack_imports_{'_'.join(columns)}", "slack_imports", columns, if_not_exists=True
        )
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS import_id UUID")
    op.execute(f"ALTER TABLE messages DROP CONSTRAINT IF EXISTS {_FK}")
    op.execute(
        f"ALTER TABLE messages ADD CONSTRAINT {_FK} FOREIGN KEY (import_id) "
        "REFERENCES slack_imports (id) ON DELETE SET NULL NOT VALID"
    )
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE messages VALIDATE CONSTRAINT {_FK}")
        # One left invalid by an interrupted build is built again.
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY {_INDEX} ON messages (import_id) "
            "WHERE import_id IS NOT NULL"
        )


def downgrade() -> None:
    op.drop_index(_INDEX, "messages")
    op.drop_constraint(_FK, "messages", type_="foreignkey")
    op.drop_column("messages", "import_id")
    op.drop_table("slack_imports")
