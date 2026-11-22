"""protect public site grants

Revision ID: 73a8da5c18b4
Revises: 6ef935ec145b
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "73a8da5c18b4"
down_revision: str | Sequence[str] | None = "6ef935ec145b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Some databases stamped at the first site revision predate reservations.
    op.create_table(
        "site_slug_reservations",
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_site_slug_reservations")),
        if_not_exists=True,
    )
    op.execute("LOCK TABLE public_sites IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        INSERT INTO site_slug_reservations (slug, project_id)
        SELECT slug, project_id FROM public_sites
        ON CONFLICT (slug) DO NOTHING
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION reserve_public_site_slug() RETURNS trigger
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
        CREATE OR REPLACE TRIGGER public_site_reserve_slug
        BEFORE INSERT OR UPDATE OF slug, project_id ON public_sites
        FOR EACH ROW EXECUTE FUNCTION reserve_public_site_slug()
    """)
    # Audit history also covers projects that are already visible again and
    # workspaces that have already re-enabled publishing.
    op.execute("""
        UPDATE public_sites AS site
        SET published_at = NULL, confirmed_by_id = NULL,
            confirmed = jsonb_build_object('revision', gen_random_uuid())
        FROM projects AS project
        JOIN workspaces AS workspace ON workspace.id = project.workspace_id
        WHERE site.project_id = project.id AND site.published_at IS NOT NULL
        AND (
            project.visibility = 'private'
            OR coalesce(workspace.settings->>'public_links',
                        CASE WHEN workspace.kind = 'personal' THEN 'editors' ELSE 'off' END) = 'off'
            OR EXISTS (
                SELECT 1 FROM audit_events AS event
                WHERE event.workspace_id = project.workspace_id
                  AND event.created_at >= site.published_at AND event.outcome = 'success'
                  AND (
                      (event.action = 'project.change_visibility'
                       AND event.target_id = project.id::text AND event.metadata->>'to' = 'private')
                      OR (event.action = 'workspace.change_settings'
                          AND event.metadata #>> '{changes,public_links,to}' = 'off')
                  )
            )
        )
    """)


def downgrade() -> None:
    # Keep historical addresses reserved until the site feature is removed.
    pass
