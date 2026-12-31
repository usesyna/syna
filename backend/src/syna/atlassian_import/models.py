"""An import of Confluence or Jira, what became of every element of the source, and who still
has to arrive.

* :class:`AtlassianImport`: one backup brought into a workspace.
* :class:`AtlassianObject`: what of a site is in the workspace, by its id in the source. It
  outlives the import that made it: a second backup of the same site finds it, and so does the
  backup of the other product (a page that names an issue).
* :class:`AtlassianOutcome`: the report, one row for each element of the source.
* :class:`AtlassianReader`: who read something in the source and has no account yet.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, string_enum
from syna.workspaces.models import Role


class Product(enum.StrEnum):
    CONFLUENCE = "confluence"
    JIRA = "jira"


class AtlassianImportState(enum.StrEnum):
    """As those of an import of Slack (``syna.slack_import.models``)."""

    ANALYZING = "analyzing"
    ANALYZED = "analyzed"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    REMOVING = "removing"
    REMOVED = "removed"
    REMOVE_FAILED = "remove_failed"
    CANCELLED = "cancelled"


class AtlassianImport(Base):
    __tablename__ = "atlassian_imports"
    __table_args__ = (
        Index(None, "workspace_id", "created_at"),
        Index(None, "state", "state_changed_at"),
        CheckConstraint("archive_id IS NULL OR server_path IS NULL", name="one_source"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Known once the archive is read.
    product: Mapped[Product | None] = mapped_column(string_enum(Product, "product"))
    # Which site it is a backup of (:func:`syna.atlassian_import.service.site_of`). The ids of
    # what is written come from it: two backups of one site meet, two sites never do.
    site: Mapped[str | None] = mapped_column(String(255))
    file_name: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # Where the backup is: uploaded, and removed once the import is over, or a path inside the
    # folder the operator named (``atlassian_import_dir``), which is only ever read.
    archive_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    server_path: Mapped[str | None] = mapped_column(String(1024))
    # Started from the command line of the server: the path is any of its disk, and no worker
    # takes the work, which goes on where the command runs.
    by_operator: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The folder of the attachments when it is apart from the backup, as Jira leaves it.
    files_path: Mapped[str | None] = mapped_column(String(1024))
    # What only the admin knows of how to read it, where they said: {"timezone"}, that of the
    # old server; {"nested_groups"}, whether who is in a group of a group is in the outer one.
    reading: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    state: Mapped[AtlassianImportState] = mapped_column(string_enum(AtlassianImportState, "state"))
    state_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # What the backup holds, for the admin to choose from: {"people", "places", "groups",
    # "counts", "losses"...}. Only who started the import reads it.
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # {"people": {source key: user id}, "places": {source id of the space or project: {"name",
    # "level_rank", "open"}}, "groups": {name of a group the backup does not describe: id of a
    # group here}, "members": {the same name: the user ids in it when it was confirmed},
    # "accepted": [codes of ``service.MUST_ACCEPT``], "people_active": whether who a backup names
    # without saying who had left could still log in, "parity": whether to make the document,
    # "language": of the few words the import adds, when it is not to be that of who runs it}.
    choices: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Where each chosen space or project goes, fixed when the import is confirmed:
    # {source id: {"project_id", "level_rank", "created", "done", ...}}.
    targets: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # How far the run got: {"phase": name, "items": how many of its items are written}. Moved
    # in the transaction that writes them.
    cursor: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # While it works: {"phase", "done", "total"}.
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The outcomes counted when it ended: {kind: {"same", "changed", "missing"}}.
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The way of carrying a backup over it was written with (``edition``); None: nothing was.
    edition: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(64))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The document that counts again what came in (``parity``), made after the import and apart
    # from how that went: {"state": "making", "ready" or "failed", "attempts"}; None: nobody
    # asked for it. The backup stays until it is there.
    parity: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    parity_file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    # What the words and the names in that document are hidden with (``parity.Seal``), encrypted
    # with ``syna.crypto``. Made for the first document, and the same for those after it.
    parity_key: Mapped[str | None] = mapped_column(Text)


class AtlassianObject(Base):
    """Something of a site that is in the workspace. ``id`` is worked out from the workspace,
    the site, the kind and the source id (``run.object_id``), and is also the id of what was
    made, unless ``target_id`` says another."""

    __tablename__ = "atlassian_objects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "site", "kind", "source_id"),
        Index(None, "import_id", "kind"),
        Index(None, "target_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    site: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[str] = mapped_column(String(255))
    target_id: Mapped[uuid.UUID] = mapped_column()
    # The import that made it: undoing that one takes it out.
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("atlassian_imports.id", ondelete="SET NULL")
    )
    # What tells whether somebody changed it since, such as {"version": 3}.
    mark: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class OutcomeState(enum.StrEnum):
    SAME = "same"
    # There, in another form: ``code`` says which.
    CHANGED = "changed"
    MISSING = "missing"


class AtlassianOutcome(Base):
    """What became of one element of the source. ``id`` is worked out from the import, the
    kind and the source id: written again, it is the same row."""

    __tablename__ = "atlassian_outcomes"
    __table_args__ = (
        Index(None, "import_id", "kind", "state", "code"),
        Index(None, "target_id", postgresql_where=text("target_id IS NOT NULL")),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("atlassian_imports.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[str] = mapped_column(String(255))
    # The space or the project of the source it is in.
    place: Mapped[str | None] = mapped_column(String(255))
    target_id: Mapped[uuid.UUID | None] = mapped_column()
    state: Mapped[OutcomeState] = mapped_column(string_enum(OutcomeState, "state"))
    code: Mapped[str | None] = mapped_column(String(64))
    # Names and counts, never words of a page or an issue.
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class AtlassianReader(Base):
    """Somebody the source let read, known by their address, who is not in the workspace yet.
    Once they are, with that address, they get what is written here and the row goes."""

    __tablename__ = "atlassian_readers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_atlassian_readers_project",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_atlassian_readers_audience",
            ondelete="CASCADE",
        ),
        CheckConstraint("role <> 'owner' AND role <> 'guest'", name="role_in_project"),
        CheckConstraint("(role IS NULL) <> (audience_id IS NULL)", name="project_or_audience"),
        Index(None, "workspace_id", "email"),
        Index(None, "project_id"),
        Index(None, "audience_id", postgresql_where=text("audience_id IS NOT NULL")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("atlassian_imports.id", ondelete="SET NULL"), index=True
    )
    # In lower case, as the address of an account.
    email: Mapped[str] = mapped_column(String(320))
    project_id: Mapped[uuid.UUID] = mapped_column()
    # Their role in the project; or the audience they enter, one of its content.
    role: Mapped[Role | None] = mapped_column(string_enum(Role, "role"))
    audience_id: Mapped[uuid.UUID | None] = mapped_column()
