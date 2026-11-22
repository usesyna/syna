"""add public sites

Revision ID: 6ef935ec145b
Revises: 773ebfc3695f
Create Date: 2026-11-22 18:26:13.389003

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6ef935ec145b"
down_revision: str | Sequence[str] | None = "773ebfc3695f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "public_sites",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("icon", sa.String(length=64), nullable=True),
        sa.Column("theme", sa.String(length=8), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("root_id", sa.Uuid(), nullable=True),
        sa.Column("excluded_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "confirmed",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("confirmed_by_id", sa.Uuid(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("visits", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by_id"],
            ["users.id"],
            name=op.f("fk_public_sites_confirmed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_public_sites_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_public_sites")),
        sa.UniqueConstraint("project_id", name=op.f("uq_public_sites_project_id")),
        sa.UniqueConstraint("slug", name=op.f("uq_public_sites_slug")),
    )
    op.create_table(
        "site_slug_reservations",
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_site_slug_reservations")),
    )
    op.execute("""
        CREATE FUNCTION reserve_public_site_slug() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO site_slug_reservations (slug, project_id)
            VALUES (NEW.slug, NEW.project_id)
            ON CONFLICT (slug) DO UPDATE SET project_id = EXCLUDED.project_id
            WHERE site_slug_reservations.project_id = EXCLUDED.project_id;
            IF NOT FOUND THEN
                RAISE unique_violation USING CONSTRAINT = 'pk_site_slug_reservations',
                    MESSAGE = 'This site address is already in use';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER public_site_reserve_slug
        BEFORE INSERT OR UPDATE OF slug, project_id ON public_sites
        FOR EACH ROW EXECUTE FUNCTION reserve_public_site_slug()
    """)
    op.create_table(
        "site_content_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "revision", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_site_content_revisions")),
    )
    op.execute("""
        CREATE FUNCTION bump_publication_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                DELETE FROM site_content_revisions WHERE id = OLD.id;
                RETURN OLD;
            END IF;
            INSERT INTO site_content_revisions (id) VALUES (NEW.id)
            ON CONFLICT (id) DO UPDATE SET revision = gen_random_uuid();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER page_publication_revision
        AFTER UPDATE OF parent_id, project_id, workspace_id, level_rank, audience_id, trashed_at
        ON pages FOR EACH ROW WHEN (
            (OLD.parent_id, OLD.project_id, OLD.workspace_id, OLD.level_rank,
             OLD.audience_id, OLD.trashed_at)
            IS DISTINCT FROM
            (NEW.parent_id, NEW.project_id, NEW.workspace_id, NEW.level_rank,
             NEW.audience_id, NEW.trashed_at)
        ) EXECUTE FUNCTION bump_publication_revision()
    """)
    op.execute("""
        CREATE TRIGGER whiteboard_publication_revision
        AFTER UPDATE OF parent_page_id, project_id, workspace_id, level_rank, trashed_at
        ON whiteboards FOR EACH ROW WHEN (
            (OLD.parent_page_id, OLD.project_id, OLD.workspace_id, OLD.level_rank, OLD.trashed_at)
            IS DISTINCT FROM
            (NEW.parent_page_id, NEW.project_id, NEW.workspace_id, NEW.level_rank, NEW.trashed_at)
        ) EXECUTE FUNCTION bump_publication_revision()
    """)

    for table in ("pages", "whiteboards"):
        op.execute(f"""
            CREATE TRIGGER {table}_forget_publication_revision
            AFTER DELETE ON {table} FOR EACH ROW
            EXECUTE FUNCTION bump_publication_revision()
        """)


def downgrade() -> None:
    for table in ("pages", "whiteboards"):
        op.execute(f"DROP TRIGGER {table}_forget_publication_revision ON {table}")
    op.execute("DROP TRIGGER whiteboard_publication_revision ON whiteboards")
    op.execute("DROP TRIGGER page_publication_revision ON pages")
    op.execute("DROP FUNCTION bump_publication_revision()")
    op.drop_table("site_content_revisions")
    op.execute("DROP TRIGGER IF EXISTS public_site_reserve_slug ON public_sites")
    op.execute("DROP FUNCTION IF EXISTS reserve_public_site_slug()")
    op.drop_table("site_slug_reservations", if_exists=True)
    op.drop_table("public_sites")
