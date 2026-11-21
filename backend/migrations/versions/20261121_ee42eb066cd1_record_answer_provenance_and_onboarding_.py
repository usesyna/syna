"""record answer provenance and onboarding projects

Revision ID: ee42eb066cd1
Revises: 1d07eef55eca
Create Date: 2026-11-21 14:48:38.739650

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ee42eb066cd1"
down_revision: str | Sequence[str] | None = "1d07eef55eca"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_onboarding_projects",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("deal_row_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["deal_row_id"],
            ["pages.id"],
            name=op.f("fk_automation_onboarding_projects_deal_row_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_automation_onboarding_projects_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_onboarding_projects")),
        sa.UniqueConstraint(
            "deal_row_id", name=op.f("uq_automation_onboarding_projects_deal_row_id")
        ),
    )
    op.create_index(
        op.f("ix_automation_onboarding_projects_project_id"),
        "automation_onboarding_projects",
        ["project_id"],
        unique=False,
    )
    op.create_table(
        "page_answer_provenance",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("source_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_answer_provenance_page_id_pages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_page_answer_provenance_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_answer_provenance")),
    )
    op.create_index(
        op.f("ix_page_answer_provenance_page_id"),
        "page_answer_provenance",
        ["page_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_page_answer_provenance_workspace_id"),
        "page_answer_provenance",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_page_answer_provenance_workspace_id"), table_name="page_answer_provenance"
    )
    op.drop_index(op.f("ix_page_answer_provenance_page_id"), table_name="page_answer_provenance")
    op.drop_table("page_answer_provenance")
    op.drop_index(
        op.f("ix_automation_onboarding_projects_project_id"),
        table_name="automation_onboarding_projects",
    )
    op.drop_table("automation_onboarding_projects")
