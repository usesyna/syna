"""Keep who could read a purged memory item, page or whiteboard.

A page that cites or links to a purged target shows it as deleted, to who could have
opened it. Without a trace of the target that is not known: the reference of an id of no
row at all is taken out, as one of something the reader may not open.

Revision ID: 7c3e5a91d204
Revises: 1a02958a6c46
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c3e5a91d204"
down_revision: str | Sequence[str] | None = "1a02958a6c46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    op.create_table(
        "purged_targets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("audience_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_purged_targets_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purged_targets")),
    )
    op.create_index(op.f("ix_purged_targets_project_id"), "purged_targets", ["project_id"])
    # With the project gone too (a cascade), there is nothing to keep it for.
    op.execute("""
        CREATE FUNCTION keep_purged_target() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO purged_targets (id, project_id, level_rank, audience_id)
            SELECT OLD.id, OLD.project_id, OLD.level_rank, (to_jsonb(OLD) ->> 'audience_id')::uuid
            WHERE EXISTS (SELECT 1 FROM projects WHERE id = OLD.project_id)
            ON CONFLICT (id) DO NOTHING;
            RETURN NULL;
        END;
        $$
    """)
    for table in _TABLES:
        op.execute(f"""
            CREATE TRIGGER {table}_keep_purged_target AFTER DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION keep_purged_target()
        """)
    # What was purged before is known by the pages that still refer to it only: it counts as
    # readable by who reads the most confidential of them.
    op.execute("""
        INSERT INTO purged_targets (id, project_id, level_rank, audience_id)
        SELECT DISTINCT ON (reference.target_id)
            reference.target_id, page.project_id, page.level_rank, page.audience_id
        FROM page_references reference JOIN pages page ON page.id = reference.page_id
        WHERE reference.target_type IN ('memory_item', 'page', 'whiteboard')
          AND NOT EXISTS (SELECT 1 FROM memory_items WHERE id = reference.target_id)
          AND NOT EXISTS (SELECT 1 FROM pages WHERE id = reference.target_id)
          AND NOT EXISTS (SELECT 1 FROM whiteboards WHERE id = reference.target_id)
        ORDER BY reference.target_id, page.level_rank DESC
    """)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TRIGGER {table}_keep_purged_target ON {table}")
    op.execute("DROP FUNCTION keep_purged_target()")
    op.drop_table("purged_targets")
