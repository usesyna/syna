"""refresh whiteboard image previews

Revision ID: a7c392e8f01b
Revises: 1395012e1e24
"""

from alembic import op

revision = "a7c392e8f01b"
down_revision = "1395012e1e24"


def upgrade() -> None:
    # Old worker previews drew rectangles. Old client previews may contain foreign images.
    op.execute("""
        UPDATE whiteboards
        SET preview = NULL, preview_type = NULL
        WHERE preview_type IS NOT NULL
          AND jsonb_path_exists(content_json, '$.elements[*] ? (@.type == "image")')
    """)


def downgrade() -> None:
    # Previews are a cache and will be generated again as needed.
    pass
