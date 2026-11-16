"""Foundation tables: accounts, tenancy, roles and confidentiality levels."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class Role(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"

    def at_least(self, minimum: "Role") -> bool:
        return _ROLE_ORDER[self] >= _ROLE_ORDER[minimum]


_ROLE_ORDER = {Role.VIEWER: 0, Role.EDITOR: 1, Role.ADMIN: 2, Role.OWNER: 3}


class WorkspaceKind(enum.StrEnum):
    COMPANY = "company"
    PERSONAL = "personal"


class ProjectVisibility(enum.StrEnum):
    WORKSPACE = "workspace"
    PRIVATE = "private"


class FactReviewMode(enum.StrEnum):
    AUTO = "auto"
    QUEUE = "queue"


def _enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    """String column restricted to the enum values by a CHECK constraint."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=16,
        create_constraint=True,
        values_callable=lambda cls: [member.value for member in cls],
    )


class User(UpdatedAtMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_instance_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class UserSession(Base):
    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Workspace(UpdatedAtMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    kind: Mapped[WorkspaceKind] = mapped_column(_enum(WorkspaceKind, "kind"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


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
    role: Mapped[Role] = mapped_column(_enum(Role, "role"))
    # Ignored for owners, whose clearance is unlimited (see syna.permissions).
    clearance_rank: Mapped[int] = mapped_column(Integer)


class Project(UpdatedAtMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug"),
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
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(63))
    visibility: Mapped[ProjectVisibility] = mapped_column(_enum(ProjectVisibility, "visibility"))
    default_level_rank: Mapped[int] = mapped_column(Integer)
    fact_review_mode: Mapped[FactReviewMode] = mapped_column(
        _enum(FactReviewMode, "fact_review_mode"), server_default=FactReviewMode.AUTO.value
    )
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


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
    role: Mapped[Role | None] = mapped_column(_enum(Role, "role"))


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
    role: Mapped[Role] = mapped_column(_enum(Role, "role"))
    clearance_rank: Mapped[int] = mapped_column(Integer)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PersonalAccessToken(Base):
    __tablename__ = "personal_access_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # NULL means every workspace of the owner. Deleting the workspace deletes the
    # token: it must never widen to all workspaces.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    read_only: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
