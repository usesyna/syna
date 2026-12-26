"""Tenancy: workspaces, confidentiality levels, members, projects and invites."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class Role(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"
    # An external person who only takes part in the conversations they were added to.
    GUEST = "guest"

    def at_least(self, minimum: "Role") -> bool:
        return _ROLE_ORDER[self] >= _ROLE_ORDER[minimum]


_ROLE_ORDER = {Role.GUEST: -1, Role.VIEWER: 0, Role.EDITOR: 1, Role.ADMIN: 2, Role.OWNER: 3}


class MembershipStatus(enum.StrEnum):
    ACTIVE = "active"
    # Kept as a member, but left out of the access scope until reactivated.
    SUSPENDED = "suspended"


class WorkspaceKind(enum.StrEnum):
    COMPANY = "company"
    PERSONAL = "personal"


class ProjectVisibility(enum.StrEnum):
    WORKSPACE = "workspace"
    PRIVATE = "private"


class FactReviewMode(enum.StrEnum):
    AUTO = "auto"
    QUEUE = "queue"


class RowPageLayout(enum.StrEnum):
    """Where the page of a row shows its properties."""

    STACKED = "stacked"
    PANEL = "panel"
    TABS = "tabs"


class Workspace(UpdatedAtMixin, Base):
    __tablename__ = "workspaces"
    __table_args__ = (Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),)

    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    kind: Mapped[WorkspaceKind] = mapped_column(string_enum(WorkspaceKind, "kind"))
    # An emoji, like the icon of a page.
    icon: Mapped[str | None] = mapped_column(String(64))
    default_full_width: Mapped[bool] = mapped_column(server_default=text("true"))
    default_show_subpages: Mapped[bool] = mapped_column(server_default=text("true"))
    default_show_backlinks: Mapped[bool] = mapped_column(server_default=text("true"))
    # Of the pages of rows. NULL follows the instance.
    default_page_layout: Mapped[RowPageLayout | None] = mapped_column(
        string_enum(RowPageLayout, "default_page_layout", length=16)
    )
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Filled with sample content (syna.sample) and removable as a whole.
    is_sample: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConfidentialityLevel(Base):
    __tablename__ = "confidentiality_levels"
    __table_args__ = (
        # Also the target of the composite foreign keys that keep every stored
        # rank (clearances, project defaults) pointing at a level of the same workspace.
        UniqueConstraint("workspace_id", "rank"),
        UniqueConstraint("workspace_id", "name"),
        CheckConstraint("rank >= 0", name="rank_non_negative"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(60))
    rank: Mapped[int] = mapped_column(Integer)
    color: Mapped[str] = mapped_column(String(7))


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_workspace_members_clearance_level",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(string_enum(Role, "role"))
    # Ignored for owners, whose clearance is unlimited (see syna.permissions).
    clearance_rank: Mapped[int] = mapped_column(Integer)
    status: Mapped[MembershipStatus] = mapped_column(
        string_enum(MembershipStatus, "status"), server_default=MembershipStatus.ACTIVE.value
    )
    # False: of the projects open to the workspace, only those the person was added to.
    all_projects: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class Project(UpdatedAtMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug"),
        CheckConstraint("verification_days IN (0, 30, 90, 180)", name="verification_days_known"),
        # Target of project_members' composite foreign key.
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "default_level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_projects_default_level",
        ),
        Index(
            "uq_projects_workspace_id_default",
            "workspace_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
        Index(None, "home_page_id", postgresql_where=text("home_page_id IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(63))
    # An emoji, like the icon of a page.
    icon: Mapped[str | None] = mapped_column(String(64))
    visibility: Mapped[ProjectVisibility] = mapped_column(
        string_enum(ProjectVisibility, "visibility")
    )
    default_level_rank: Mapped[int] = mapped_column(Integer)
    default_full_width: Mapped[bool | None] = mapped_column()
    default_show_subpages: Mapped[bool | None] = mapped_column()
    default_show_backlinks: Mapped[bool | None] = mapped_column()
    default_page_layout: Mapped[RowPageLayout | None] = mapped_column(
        string_enum(RowPageLayout, "default_page_layout", length=16)
    )
    fact_review_mode: Mapped[FactReviewMode] = mapped_column(
        string_enum(FactReviewMode, "fact_review_mode"), server_default=FactReviewMode.AUTO.value
    )
    verification_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))
    verification_reset_on_edit: Mapped[bool] = mapped_column(server_default=text("false"))
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The page shown when the project is opened, for whoever can read it
    # (``syna.pages.project_home``); None for the overview.
    home_page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pages.id", ondelete="SET NULL", use_alter=True)
    )
    # Put away: out of the sidebar and the lists, still readable and searchable.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    was_default_when_trashed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    trash_replacement_id: Mapped[uuid.UUID | None] = mapped_column()
    # What the admins of the project tell the agents that work in it, as Markdown
    # (``syna.agent_guides``): a setting, never indexed for search or the memory.
    agent_guide: Mapped[str] = mapped_column(Text, server_default=text("''"))
    # When the guide was last cleared (``syna.mcp.guides``), None while it has one.
    agent_guide_withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the guide last changed, and who changed it.
    agent_guide_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_guide_edited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class ProjectMember(Base):
    """Explicit membership of a project.

    ``workspace_id`` is repeated here so the database guarantees that a project
    member is a member of the project's workspace, and removes the row when the
    workspace membership ends.
    """

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_project_members_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_project_members_workspace_member",
            ondelete="CASCADE",
        ),
        CheckConstraint("role <> 'owner'", name="role_not_owner"),
        Index(None, "workspace_id", "user_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    # NULL keeps the workspace role; a value replaces it inside the project.
    role: Mapped[Role | None] = mapped_column(string_enum(Role, "role"))


class Invite(Base):
    __tablename__ = "invites"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_invites_clearance_level",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[Role] = mapped_column(string_enum(Role, "role"))
    clearance_rank: Mapped[int] = mapped_column(Integer)
    # Project memberships created on acceptance: [{"project_id": "...", "role": "editor" | null}].
    project_memberships: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    # False: of the projects open to the workspace, only those the person was added to.
    all_projects: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Guests only: the conversations they join on acceptance, as id strings.
    conversation_ids: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Guests only: those of ``conversation_ids`` that were private when the invitation was made
    # (by a person at a browser). Any other conversation private by then is skipped.
    private_conversation_ids: Mapped[list[str]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Who joined with it, and how many of the rows assigned to it were waiting for them.
    accepted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    assigned_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
