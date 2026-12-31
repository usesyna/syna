"""The imports of Confluence and Jira.

Four new tables. ``origin``, on the pages, their versions, the comments, the audiences and the
imported files, is new and empty: names of the product something comes from, only shown. A file
of an import is now of one of the pages (``import_id``) or of one of these: the constraint is
validated apart, so files are read and added meanwhile.

Revision ID: d7a3c5e19b84
Revises: c4d17e90ab52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d7a3c5e19b84"
down_revision: str | Sequence[str] | None = "c4d17e90ab52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())
_ORIGIN = ("pages", "page_revisions", "comments", "audiences", "import_assets")
_ONE_IMPORT = "ck_import_assets_one_import"
_FK = "fk_import_assets_atlassian_import_id_atlassian_imports"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Every step can run again: the last ones commit what comes before them.
    op.create_table(
        "atlassian_imports",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "product",
            sa.Enum(
                "confluence",
                "jira",
                name="product",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("site", sa.String(length=255), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("archive_id", sa.Uuid(), nullable=True),
        sa.Column("server_path", sa.String(length=1024), nullable=True),
        sa.Column("by_operator", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "reading",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("files_path", sa.String(length=1024), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "analyzing",
                "analyzed",
                "running",
                "done",
                "failed",
                "removing",
                "removed",
                "remove_failed",
                "cancelled",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column(
            "state_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("analysis", _JSON, nullable=True),
        sa.Column("choices", _JSON, nullable=False),
        sa.Column("targets", _JSON, nullable=False),
        sa.Column("cursor", _JSON, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("progress", _JSON, nullable=True),
        sa.Column("report", _JSON, nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("edition", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(length=64), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parity", _JSON, nullable=True),
        sa.Column("parity_file_id", sa.Uuid(), nullable=True),
        sa.Column("parity_key", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "archive_id IS NULL OR server_path IS NULL",
            name=op.f("ck_atlassian_imports_one_source"),
        ),
        sa.ForeignKeyConstraint(
            ["archive_id"],
            ["attachments.id"],
            name=op.f("fk_atlassian_imports_archive_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parity_file_id"],
            ["attachments.id"],
            name=op.f("fk_atlassian_imports_parity_file_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_atlassian_imports_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_atlassian_imports_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_atlassian_imports")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_imports_state_state_changed_at"),
        "atlassian_imports",
        ["state", "state_changed_at"],
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_imports_workspace_id_created_at"),
        "atlassian_imports",
        ["workspace_id", "created_at"],
        if_not_exists=True,
    )
    op.create_table(
        "atlassian_objects",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("site", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("mark", _JSON, nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["atlassian_imports.id"],
            name=op.f("fk_atlassian_objects_import_id_atlassian_imports"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_atlassian_objects_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_atlassian_objects")),
        sa.UniqueConstraint(
            "workspace_id",
            "site",
            "kind",
            "source_id",
            name=op.f("uq_atlassian_objects_workspace_id_site_kind_source_id"),
        ),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_objects_import_id_kind"),
        "atlassian_objects",
        ["import_id", "kind"],
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_objects_target_id"),
        "atlassian_objects",
        ["target_id"],
        if_not_exists=True,
    )
    op.create_table(
        "atlassian_outcomes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("place", sa.String(length=255), nullable=True),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "same",
                "changed",
                "missing",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("detail", _JSON, nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["atlassian_imports.id"],
            name=op.f("fk_atlassian_outcomes_import_id_atlassian_imports"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_atlassian_outcomes")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_outcomes_import_id_kind_state_code"),
        "atlassian_outcomes",
        ["import_id", "kind", "state", "code"],
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_outcomes_target_id"),
        "atlassian_outcomes",
        ["target_id"],
        if_not_exists=True,
        postgresql_where=sa.text("target_id IS NOT NULL"),
    )
    op.create_table(
        "atlassian_readers",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "owner",
                "admin",
                "editor",
                "viewer",
                "guest",
                name="role",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=True,
        ),
        sa.Column("audience_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "role <> 'owner' AND role <> 'guest'", name=op.f("ck_atlassian_readers_role_in_project")
        ),
        sa.CheckConstraint(
            "(role IS NULL) <> (audience_id IS NULL)",
            name=op.f("ck_atlassian_readers_project_or_audience"),
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["atlassian_imports.id"],
            name=op.f("fk_atlassian_readers_import_id_atlassian_imports"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_atlassian_readers_audience",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_atlassian_readers_project",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_atlassian_readers")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_readers_audience_id"),
        "atlassian_readers",
        ["audience_id"],
        if_not_exists=True,
        postgresql_where=sa.text("audience_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_atlassian_readers_import_id"),
        "atlassian_readers",
        ["import_id"],
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_readers_project_id"),
        "atlassian_readers",
        ["project_id"],
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_atlassian_readers_workspace_id_email"),
        "atlassian_readers",
        ["workspace_id", "email"],
        if_not_exists=True,
    )
    for table in _ORIGIN:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS origin JSONB")
    op.execute(
        "ALTER TABLE import_assets ALTER COLUMN import_id DROP NOT NULL, "
        "ADD COLUMN IF NOT EXISTS atlassian_import_id UUID"
    )
    op.create_index(
        op.f("ix_import_assets_atlassian_import_id"),
        "import_assets",
        ["atlassian_import_id"],
        postgresql_where=sa.text("atlassian_import_id IS NOT NULL"),
        if_not_exists=True,
    )
    op.execute(
        f"ALTER TABLE import_assets DROP CONSTRAINT IF EXISTS {_FK}, "
        f"DROP CONSTRAINT IF EXISTS {_ONE_IMPORT}"
    )
    op.execute(
        f"ALTER TABLE import_assets ADD CONSTRAINT {_FK} FOREIGN KEY (atlassian_import_id) "
        "REFERENCES atlassian_imports (id) ON DELETE CASCADE NOT VALID, "
        f"ADD CONSTRAINT {_ONE_IMPORT} CHECK "
        "((import_id IS NULL) <> (atlassian_import_id IS NULL)) NOT VALID"
    )
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE import_assets VALIDATE CONSTRAINT {_FK}")
        op.execute(f"ALTER TABLE import_assets VALIDATE CONSTRAINT {_ONE_IMPORT}")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # Not waited for, as by the downgrade of the floors of imported files.
    op.execute("LOCK TABLE import_assets IN ACCESS EXCLUSIVE MODE NOWAIT")
    # The files of these imports stay, as files somebody added to their page.
    op.execute(
        "WITH gone AS (DELETE FROM import_assets WHERE import_id IS NULL RETURNING attachment_id) "
        "UPDATE attachments SET purpose = 'page' WHERE id IN (SELECT attachment_id FROM gone)"
    )
    op.drop_constraint(op.f(_ONE_IMPORT), "import_assets", type_="check")
    op.drop_column("import_assets", "atlassian_import_id")
    op.alter_column("import_assets", "import_id", nullable=False)
    for table in _ORIGIN:
        op.drop_column(table, "origin")
    for table in ("readers", "outcomes", "objects", "imports"):
        op.drop_table(f"atlassian_{table}")
