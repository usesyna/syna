"""Skills: agent instructions and their files, versioned and approved by a second admin."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum
from syna.skills import content as skill_content


class SkillVersionState(enum.StrEnum):
    IN_REVIEW = "in_review"
    CHANGES_REQUESTED = "changes_requested"
    APPROVED = "approved"
    WITHDRAWN = "withdrawn"


class SkillClient(enum.StrEnum):
    CLAUDE_CODE = "claude_code"
    CLAUDE_AI = "claude_ai"


class Skill(Base):
    """A skill of a project: its identity and its draft, the working copy editors change.

    It has the access of its project and a level, never below the project's
    default when created. What agents receive is a version (``SkillVersion``),
    never the draft.
    """

    __tablename__ = "skills"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_skills_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_skills_level",
        ),
        # The name agents know it by, trashed skills included.
        UniqueConstraint("project_id", "slug"),
        Index(None, "project_id", "updated_at"),
        Index(None, "trashed_at", postgresql_where=text("trashed_at IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    project_id: Mapped[uuid.UUID] = mapped_column()
    level_rank: Mapped[int] = mapped_column(Integer)
    # The ``name`` of the Agent Skills format; fixed once a version is approved.
    slug: Mapped[str] = mapped_column(String(64))

    # The draft. Its attached files are ``SkillDraftFile`` rows.
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, server_default="")
    body: Mapped[str] = mapped_column(Text, server_default="")
    # Incremented by every save of the draft; a save names the one it started from.
    draft_revision: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    draft_hash: Mapped[str] = mapped_column(String(64))
    # Who changed the draft since it was last proposed: none of them approves it.
    draft_editor_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), server_default=text("'{}'")
    )

    duplicated_from_id: Mapped[uuid.UUID | None] = mapped_column()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=101
    )
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _StoredFile:
    """``content`` as :mod:`syna.skills.content` handles it, an image as a data URI; the
    column holds the text, or the base64 of an image with ``encoding`` ``base64``."""

    path: str
    stored_content: str
    encoding: str

    @property
    def content(self) -> str:
        return skill_content.loaded(self.path, self.stored_content, self.encoding)

    @content.setter
    def content(self, value: str) -> None:
        self.stored_content, self.encoding = skill_content.stored(value)


class SkillDraftFile(_StoredFile, Base):
    """A file attached to the draft of a skill, scripts included: text, or a small image."""

    __tablename__ = "skill_draft_files"
    __table_args__ = (UniqueConstraint("skill_id", "path"),)

    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(255))
    stored_content: Mapped[str] = mapped_column("content", Text)
    encoding: Mapped[str] = mapped_column(String(8), server_default="text")
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)


class SkillDraftRevision(Base):
    """A save of the draft, kept so that what an earlier save held can be read back.

    The fields are kept as saved; of the attached files only those the save changed
    (``None`` for one it removed). The files of a revision are those of every save up to
    it, the first one (revision 0, the skill as created) holding all of them.
    """

    __tablename__ = "skill_draft_revisions"
    __table_args__ = (UniqueConstraint("skill_id", "revision"),)

    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, deferred=True)
    files: Mapped[dict[str, str | None]] = mapped_column(JSONB, server_default=text("'{}'"))
    editor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SkillVersion(Base):
    """A proposed version of a skill: a snapshot of its draft, numbered per skill.

    An open proposal (in review or with changes requested) can be revised from the
    draft; an approved one never changes again. ``approved_hash`` is the content hash
    the approver saw: the version is served only while its content still has it.
    """

    __tablename__ = "skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "number"),
        # At most one open proposal per skill.
        Index(
            "uq_skill_versions_open",
            "skill_id",
            unique=True,
            postgresql_where=text("state IN ('in_review', 'changes_requested')"),
        ),
    )

    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    # Incremented every time an open proposal is revised from the draft.
    revision: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    state: Mapped[SkillVersionState] = mapped_column(
        string_enum(SkillVersionState, "state", length=24)
    )
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    # The last approved version when it was proposed: what the review compares with.
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="SET NULL")
    )
    rollback_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="SET NULL")
    )
    # What changes, or why it is rolled back, in the words of who proposed it.
    note: Mapped[str] = mapped_column(Text, server_default="")
    # Who wrote it: none of them can approve it.
    author_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), server_default=text("'{}'"))
    proposed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    proposed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # The admin the proposer asked to review it; any other eligible admin can decide.
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, server_default="")
    approved_hash: Mapped[str | None] = mapped_column(String(64))
    # Who approved it, kept apart from ``decided_by_id`` with no reference to the person, so
    # that deleting them leaves it: a version that names no approver is not served.
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    approved_project_id: Mapped[uuid.UUID | None] = mapped_column()
    # Taken away from every client, without approval: removing runs nothing.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The revision of the draft a rollback was proposed from: the draft follows the
    # approved rollback only when nobody saved it since.
    draft_revision: Mapped[int | None] = mapped_column(Integer)


class SkillRevision(Base):
    """A revision of a proposal, kept as it was proposed so that what was reviewed and
    commented on stays readable, with who wrote it and what was decided on it. The version
    holds a copy of its current revision."""

    __tablename__ = "skill_revisions"
    __table_args__ = (UniqueConstraint("version_id", "revision"),)

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="CASCADE")
    )
    revision: Mapped[int] = mapped_column(Integer)
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, server_default="")
    author_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), server_default=text("'{}'"))
    proposed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    proposed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # The reviewer asked for, and the version it brought back, as this revision had them.
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rollback_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="SET NULL")
    )
    # What it was reviewed against: a suspension later compares the open proposal with
    # nothing, and what an earlier revision was compared with stays told.
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="SET NULL")
    )
    # Where the review of this revision stood when the next one replaced it; None while
    # it is the current one (the version says).
    state: Mapped[SkillVersionState | None] = mapped_column(
        string_enum(SkillVersionState, "state", length=24)
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, server_default="")


class SkillVersionFile(_StoredFile, Base):
    """A file attached to a revision of a version, as it was proposed."""

    __tablename__ = "skill_version_files"
    __table_args__ = (UniqueConstraint("version_id", "revision", "path"),)

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="CASCADE")
    )
    revision: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(255))
    stored_content: Mapped[str] = mapped_column("content", Text)
    encoding: Mapped[str] = mapped_column(String(8), server_default="text")
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)


class SkillReviewMark(Base):
    """A changed file a reviewer marked as seen, as it was then (``sha256``, None when the
    change is its removal). A later revision that changes the file voids the mark."""

    __tablename__ = "skill_review_marks"
    __table_args__ = (UniqueConstraint("version_id", "user_id", "path"),)

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str | None] = mapped_column(String(64))


class SkillReviewComment(Base):
    """A comment on a line of a file of a proposal (or on the whole file without a line)."""

    __tablename__ = "skill_review_comments"
    __table_args__ = (Index(None, "version_id", "created_at"),)

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="CASCADE")
    )
    # The revision of the proposal the comment was written on.
    revision: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(255))
    line: Mapped[int | None] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SkillUsage(Base):
    """Which version of a skill a person has, as their client last reported it.

    Claude Code reports what it synced; a Claude.ai zip is recorded when it is
    downloaded, which says nothing about whether it is in use.
    """

    __tablename__ = "skill_usage"
    __table_args__ = (UniqueConstraint("skill_id", "user_id", "client", "installation_id"),)

    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    client: Mapped[SkillClient] = mapped_column(string_enum(SkillClient, "client"))
    # The installation of the client on a computer; empty when it has none.
    installation_id: Mapped[str] = mapped_column(String(64), server_default="")
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", ondelete="SET NULL")
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
