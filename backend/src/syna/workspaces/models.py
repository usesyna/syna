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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin, string_enum


class Role(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"
    # An external person who only takes part in the conversations they were added to.
    GUEST = "guest"

    @property
    def order(self) -> int:
        return _ROLE_ORDER[self]

    def at_least(self, minimum: "Role") -> bool:
        return self.order >= minimum.order


_ROLE_ORDER = {Role.GUEST: -1, Role.VIEWER: 0, Role.EDITOR: 1, Role.ADMIN: 2, Role.OWNER: 3}


class Duty(enum.StrEnum):
    """A part of the administration an owner gives to a member who is not an admin."""

    PEOPLE = "people"
    AI = "ai"
    SECURITY = "security"


class Action(enum.StrEnum):
    """What a workspace decides who may do. Each is a field of its settings
    (``syna.workspaces.settings``), checked by ``syna.permissions``."""

    CREATE_PROJECTS = "create_projects"
    PUBLISH = "public_links"
    EXPORT = "export"
    GUESTS = "guests"
    PERSONAL_SOURCES = "personal_sources"
    CONNECT_APPS = "connect_apps"
    CREATE_AGENTS = "create_agents"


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


def _as(column: str):
    """A column that starts as another one of the same new row, given by hand unless it says
    it was not."""

    def default(context: Any) -> Any:
        row = context.get_current_parameters()
        return row.get(column) if row.get("by_hand", True) else None

    return default


class WorkspaceMember(Base):
    """A person in a workspace. ``role``, ``clearance_rank`` and ``valid_until`` are what
    counts, for whoever reads access; ``given_role``, ``given_clearance_rank`` and ``ends_at``
    are what was given to the person by hand, from which ``syna.workspaces.access``, the only
    writer, works them out together with their groups."""

    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_workspace_members_clearance_level",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "given_clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_workspace_members_given_clearance_level",
        ),
        CheckConstraint("NOT (is_external AND all_projects)", name="external_is_limited"),
        Index(None, "valid_until", postgresql_where=text("valid_until IS NOT NULL")),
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
    # From outside the company, always limited to some projects: of the people here, sees only
    # those of their projects and conversations (``syna.workspaces.people``).
    is_external: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    given_role: Mapped[Role] = mapped_column(string_enum(Role, "given_role"), default=_as("role"))
    given_clearance_rank: Mapped[int] = mapped_column(Integer, default=_as("clearance_rank"))
    # Given by an owner to someone who is not an admin, never by a group (``Duty``).
    duties: Mapped[tuple[str, ...]] = mapped_column(
        ARRAY(String(16), as_tuple=True), server_default=text("'{}'")
    )
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # From then on the membership gives nothing, until it is worked out again.
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The ``ends_at`` that was announced already (``syna.workspaces.ends``).
    told_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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

    ``role`` and ``valid_until`` are what counts, ``given_role`` and ``ends_at`` what was given
    by hand, when the person was added by hand (``by_hand``) and not only by a group: written
    by ``syna.workspaces.access`` alone, as :class:`WorkspaceMember`.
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
        CheckConstraint("given_role <> 'owner'", name="given_role_not_owner"),
        CheckConstraint(
            "by_hand OR (given_role IS NULL AND ends_at IS NULL)", name="given_by_hand"
        ),
        Index(None, "workspace_id", "user_id"),
        Index(None, "valid_until", postgresql_where=text("valid_until IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    # NULL keeps the workspace role; a value replaces it inside the project.
    role: Mapped[Role | None] = mapped_column(string_enum(Role, "role"))
    by_hand: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    given_role: Mapped[Role | None] = mapped_column(
        string_enum(Role, "given_role"), default=_as("role")
    )
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # From then on the project is not reached, until it is worked out again.
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    told_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who added them by hand. NULL for whom it was not kept.
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class GroupOrigin(enum.StrEnum):
    """Who says who is in a group: people in Syna, or the sign-in system of the company."""

    SYNA = "syna"
    COMPANY = "company"


class Group(Base):
    """People of a workspace taken together: mentioned as ``@name`` (``syna.messaging.groups``)
    and, when it has a role, a clearance or projects, given those on top of what each has."""

    __tablename__ = "groups"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        # Target of the composite foreign keys that keep a group inside its workspace.
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_groups_clearance_level",
        ),
        # A group never makes someone an administrator.
        CheckConstraint("role IN ('editor', 'viewer')", name="role_not_admin"),
        Index(
            "uq_groups_external_id",
            "workspace_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # One word, for mentions.
    name: Mapped[str] = mapped_column(String(48))
    # As people write it, when it is not the same: "Human resources".
    title: Mapped[str | None] = mapped_column(String(60))
    role: Mapped[Role | None] = mapped_column(string_enum(Role, "role"))
    clearance_rank: Mapped[int | None] = mapped_column(Integer)
    origin: Mapped[GroupOrigin] = mapped_column(
        string_enum(GroupOrigin, "origin"), server_default=GroupOrigin.SYNA.value
    )
    # Set by an owner: who has the duty ``Duty.PEOPLE`` may add people also to this group, when
    # it opens a private project or raises a clearance.
    people_duty_adds: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # What the system of the company calls it.
    external_id: Mapped[str | None] = mapped_column(String(255))


class GroupMember(Base):
    """A member of the workspace in a group. Leaving the workspace ends it."""

    __tablename__ = "group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "group_id"],
            ["groups.workspace_id", "groups.id"],
            name="fk_group_members_group",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_members.workspace_id", "workspace_members.user_id"],
            name="fk_group_members_workspace_member",
            ondelete="CASCADE",
        ),
        Index(None, "workspace_id", "user_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    group_id: Mapped[uuid.UUID] = mapped_column()
    user_id: Mapped[uuid.UUID] = mapped_column()
    # The order the people were put in.
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Who chooses the people of the group.
    is_responsible: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    told_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    origin: Mapped[GroupOrigin] = mapped_column(
        string_enum(GroupOrigin, "origin"), server_default=GroupOrigin.SYNA.value
    )


class GroupProject(Base):
    """A project a group opens to its people, with their role there."""

    __tablename__ = "group_projects"
    __table_args__ = (
        UniqueConstraint("group_id", "project_id"),
        ForeignKeyConstraint(
            ["workspace_id", "group_id"],
            ["groups.workspace_id", "groups.id"],
            name="fk_group_projects_group",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_group_projects_project",
            ondelete="CASCADE",
        ),
        CheckConstraint("role IN ('admin', 'editor', 'viewer')", name="role_in_project"),
        Index(None, "workspace_id", "project_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    group_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    role: Mapped[Role] = mapped_column(string_enum(Role, "role"))


class Invite(Base):
    __tablename__ = "invites"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "clearance_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_invites_clearance_level",
        ),
        CheckConstraint("NOT (is_external AND all_projects)", name="external_is_limited"),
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
    is_external: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The groups they join on acceptance, as id strings.
    group_ids: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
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
    # Where they had been mentioned, of what they could open on joining, the latest first:
    # [{"type": "page" | "comment" | "message", "id": "..."}]
    # (``syna.workspaces.invited_mentions``).
    mentioned_in: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
