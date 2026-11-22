"""Add database form views and public submission provenance."""

from alembic import op

revision = "f103af360001"
down_revision = "3469ccbc93da"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE database_views DROP CONSTRAINT ck_database_views_layout")
    op.execute("""
        ALTER TABLE database_views ADD CONSTRAINT ck_database_views_layout
        CHECK (layout IN ('table', 'board', 'list', 'calendar', 'gallery',
                          'timeline', 'chart', 'form'))
        """)
    op.execute("""
        CREATE TABLE database_forms (
            id uuid CONSTRAINT pk_database_forms PRIMARY KEY
                CONSTRAINT fk_database_forms_id_database_views
                REFERENCES database_views(id) ON DELETE CASCADE,
            settings jsonb NOT NULL,
            editor_id uuid CONSTRAINT fk_database_forms_editor_id_users
                REFERENCES users(id) ON DELETE SET NULL,
            project_id uuid NOT NULL,
            level_rank integer NOT NULL,
            token_hash varchar(64) CONSTRAINT uq_database_forms_token_hash UNIQUE,
            token_encrypted text,
            confirmed_digest varchar(64),
            confirmed_by_id uuid CONSTRAINT fk_database_forms_confirmed_by_id_users
                REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """)
    op.execute(
        "ALTER TABLE database_rows ADD COLUMN public_form_submission boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("LOCK TABLE database_views, database_rows, database_forms IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM database_views WHERE layout = 'form')
                OR EXISTS (SELECT 1 FROM database_forms) THEN
                RAISE EXCEPTION
                    'Cannot downgrade database forms while form views or settings exist';
            END IF;
            IF EXISTS (SELECT 1 FROM database_rows WHERE public_form_submission) THEN
                RAISE EXCEPTION
                    'Cannot downgrade database forms while public submission provenance exists';
            END IF;
        END;
        $$
        """)
    op.drop_column("database_rows", "public_form_submission")
    op.drop_table("database_forms")
    op.execute("ALTER TABLE database_views DROP CONSTRAINT ck_database_views_layout")
    op.execute("""
        ALTER TABLE database_views ADD CONSTRAINT ck_database_views_layout
        CHECK (layout IN ('table', 'board', 'list', 'calendar', 'gallery', 'timeline', 'chart'))
        """)
