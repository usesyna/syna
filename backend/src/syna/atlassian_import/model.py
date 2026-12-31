"""What a backup of Confluence or Jira holds, in the words of the product it comes from.

The readers (``confluence.backup``, ``jira.backup``) fill this model from an archive and
nothing else of the import knows the format of the archive. Everything a reader could not
place is in :attr:`Backup.lost`: nothing is dropped without a word.

Ids and keys are those of the source. A person is always their ``key``: a name can change, a
key does not. What says who reads (:class:`Holder`, :class:`Restriction`, :class:`Grant`) is
kept as written, never widened: a holder the reader does not understand is ``unknown``, and
grants nobody anything.
"""

import enum
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import IO, Any, Protocol


@dataclass(frozen=True, slots=True)
class Lost:
    """Something of the source that is not carried as it was."""

    # A stable code: "macro.unknown", "attachment.missing", "restriction.unknown_group"...
    code: str
    # What it is about: "page:123", "issue:KEY-1", "space:DEV".
    subject: str
    # Names and counts for the report, never content of a restricted page.
    detail: dict[str, Any] = field(default_factory=dict)
    # Whether something is missing, or is there in another form.
    severity: str = "changed"  # "missing" | "changed"


@dataclass(frozen=True, slots=True)
class Person:
    key: str
    username: str
    name: str
    email: str | None
    active: bool = True


@dataclass(frozen=True, slots=True)
class Group:
    name: str
    # Keys of people, with those of nested groups already in it.
    members: frozenset[str]
    # False when the backup names the group without saying who is in it.
    known: bool = True


class HolderKind(enum.StrEnum):
    USER = "user"
    GROUP = "group"
    # Anyone, also without an account.
    ANONYMOUS = "anonymous"
    # Anyone with an account.
    LOGGED_IN = "logged_in"
    # Jira: the people a field of the issue names.
    REPORTER = "reporter"
    ASSIGNEE = "assignee"
    USER_FIELD = "user_field"
    GROUP_FIELD = "group_field"
    PROJECT_LEAD = "project_lead"
    PROJECT_ROLE = "project_role"
    # Not understood: grants nobody anything.
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Holder:
    kind: HolderKind
    # Key of the person, name of the group, id of the field or of the role.
    value: str | None = None


@dataclass(frozen=True, slots=True)
class Grant:
    """A permission of a space or of a permission scheme, with who holds it."""

    # As the source calls it: "VIEWSPACE", "EDITSPACE", "BROWSE_PROJECTS"...
    permission: str
    holder: Holder


@dataclass(frozen=True, slots=True)
class Text:
    # "storage" (XHTML of Confluence), "wiki" (markup of Jira and old Confluence), "html", "plain"
    format: str
    text: str


@dataclass(frozen=True, slots=True)
class Attachment:
    id: str
    name: str
    version: int
    media_type: str | None
    size: int | None
    at: datetime | None
    by: str | None
    note: str | None = None
    # Whether the bytes are in the backup.
    present: bool = True


# --- Confluence -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Space:
    id: str
    key: str
    name: str
    personal: bool
    archived: bool
    home_page_id: str | None
    description: Text | None
    grants: tuple[Grant, ...]
    at: datetime | None = None
    by: str | None = None


@dataclass(frozen=True, slots=True)
class Restriction:
    """Who a page is kept for. Of one page only: those of its ancestors apply too."""

    # "view" or "edit".
    mode: str
    holders: tuple[Holder, ...]


@dataclass(frozen=True, slots=True)
class Content:
    """A page or a blog post as it is now."""

    id: str
    space_id: str
    kind: str  # "page" | "blog"
    title: str
    parent_id: str | None
    # Among its siblings; None: by title, as Confluence shows it.
    position: int | None
    version: int
    at: datetime | None
    by: str | None
    changed_at: datetime | None
    changed_by: str | None
    note: str | None = None
    labels: tuple[str, ...] = ()
    restrictions: tuple[Restriction, ...] = ()


@dataclass(frozen=True, slots=True)
class Version:
    """An earlier state of a page."""

    id: str
    number: int
    title: str
    at: datetime | None
    by: str | None
    note: str | None


@dataclass(frozen=True, slots=True)
class PageComment:
    id: str
    parent_id: str | None
    at: datetime | None
    by: str | None
    changed_at: datetime | None
    body: Text
    # On a passage: the marker of the page body (``ac:inline-comment-marker``) and its words.
    marker: str | None = None
    quote: str | None = None
    resolved: bool = False


@dataclass(frozen=True, slots=True)
class PageTemplate:
    id: str
    space_id: str | None
    name: str
    description: str | None
    body: Text


class Backup(Protocol):
    """What the readers of both products give. A reader is opened on an archive, once, and
    answers from an index on disk: a backup does not have to fit in memory."""

    product: str  # "confluence" | "jira"
    product_version: str | None
    # "site" or "space" for Confluence; "site" for Jira.
    scope: str
    created_at: datetime | None
    # The address of the site, to know its own links in a text.
    base_url: str | None

    def people(self) -> Iterator[Person]: ...
    def groups(self) -> Iterator[Group]: ...
    def lost(self) -> Iterator[Lost]: ...
    def close(self) -> None: ...


class ConfluenceBackup(Backup, Protocol):
    def spaces(self) -> Iterator[Space]: ...

    # Parents before children, siblings in order. Drafts and trash are left out and counted
    # in ``lost``.
    def contents(self, space_id: str) -> Iterator[Content]: ...
    def content(self, content_id: str) -> Content | None: ...
    def body(self, content_or_version_id: str) -> Text | None: ...

    # Oldest first, without the current one.
    def versions(self, content_id: str) -> Iterator[Version]: ...
    def comments(self, content_id: str) -> Iterator[PageComment]: ...

    # The current version of each file; ``attachment_versions`` the earlier ones, oldest first.
    def attachments(self, content_id: str) -> Iterator[Attachment]: ...
    def attachment_versions(self, attachment_id: str) -> Iterator[Attachment]: ...
    def open_attachment(self, attachment_id: str, version: int) -> IO[bytes]: ...
    def templates(self) -> Iterator[PageTemplate]: ...

    # What is not carried and a text may still name: drafts, the trash, spaces not in the backup.
    # ``asides`` gives the space, a title and the id of each.
    def aside(self, content_id: str) -> Content | None: ...
    def asides(self) -> Iterator[tuple[str, str, str]]: ...

    # Each title a page of the space had before, and the id of the page.
    def former_titles(self, space_id: str) -> Iterator[tuple[str, str]]: ...

    # The titles every page and post has and had, carried or not.
    def titles(self) -> Iterator[str]: ...


# --- Jira -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RoleActor:
    role_id: str
    role_name: str
    holder: Holder


@dataclass(frozen=True, slots=True)
class Status:
    id: str
    name: str
    category: str  # "new" | "indeterminate" | "done" | "undefined"


@dataclass(frozen=True, slots=True)
class Transition:
    id: str
    name: str
    # Ids of statuses; None: from any status (a global transition).
    sources: tuple[str, ...] | None
    target: str
    # Conditions, validators and post functions as the workflow writes them:
    # {"kind": "condition"|"validator"|"function", "class": "...", "args": {...}}, conditions
    # nested as {"kind": "condition", "match": "all"|"any", "children": [...]}, with
    # "negate": True where written. All of the tuple have to hold.
    rules: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class Workflow:
    name: str
    statuses: tuple[str, ...]
    initial: str | None
    transitions: tuple[Transition, ...]


@dataclass(frozen=True, slots=True)
class Field:
    """A field of issues; the system ones have the id Jira gives them ("duedate")."""

    # "customfield_10100" for a custom one, here, in ``Issue.fields`` and in a ``Holder``.
    id: str
    name: str
    # The type key as Jira writes it: "com.atlassian.jira.plugin.system.customfieldtypes:select".
    type: str
    description: str | None = None
    # Of select fields: id to name, in order, children of a cascading one with their parent.
    options: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class NamedItem:
    """An issue type, a priority, a resolution, a component, a version, a sprint."""

    id: str
    name: str
    # What the kind has besides: dates of a version or sprint, state, lead, color, archived.
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SecurityLevel:
    id: str
    name: str
    holders: tuple[Holder, ...]


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    key: str
    name: str
    description: str | None
    lead: str | None
    archived: bool
    grants: tuple[Grant, ...]
    roles: tuple[RoleActor, ...]
    issue_types: tuple[NamedItem, ...]
    components: tuple[NamedItem, ...]
    versions: tuple[NamedItem, ...]
    security_levels: tuple[SecurityLevel, ...]
    # Issue type id to the name of its workflow.
    workflows: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Issue:
    id: str
    key: str
    number: int
    project_id: str
    type_id: str
    summary: str
    description: Text | None
    status_id: str
    priority_id: str | None
    resolution_id: str | None
    resolved_at: datetime | None
    reporter: str | None
    assignee: str | None
    creator: str | None
    at: datetime | None
    changed_at: datetime | None
    due: str | None
    environment: Text | None
    security_level_id: str | None
    parent_id: str | None
    labels: tuple[str, ...]
    component_ids: tuple[str, ...]
    fix_version_ids: tuple[str, ...]
    affects_version_ids: tuple[str, ...]
    # Seconds.
    original_estimate: int | None
    remaining_estimate: int | None
    time_spent: int | None
    votes: int
    watchers: tuple[str, ...]
    # Custom field id to value: str, float, bool, a list, keys of people, option ids, ISO dates.
    fields: dict[str, Any] = field(default_factory=dict)
    # Keys the issue had before a move.
    former_keys: tuple[str, ...] = ()
    # Put away in Jira. Who still reads it is in its security level, which a reader makes up
    # when fewer people do than read the project ("archived", "archived:<level>").
    archived: bool = False


@dataclass(frozen=True, slots=True)
class IssueComment:
    id: str
    at: datetime | None
    by: str | None
    changed_at: datetime | None
    body: Text
    # Kept for a group or a role: only they read it.
    visible_to: Holder | None = None


@dataclass(frozen=True, slots=True)
class Worklog:
    id: str
    at: datetime | None
    by: str | None
    seconds: int
    note: Text | None
    visible_to: Holder | None = None


@dataclass(frozen=True, slots=True)
class Change:
    """One field of one edit of an issue."""

    group_id: str
    at: datetime | None
    by: str | None
    field: str
    old: str | None
    new: str | None
    old_id: str | None = None
    new_id: str | None = None


@dataclass(frozen=True, slots=True)
class IssueLink:
    source_id: str
    target_id: str
    name: str
    outward: str
    inward: str


@dataclass(frozen=True, slots=True)
class RemoteLink:
    """A link of an issue to something outside Jira: a web page, a page of Confluence."""

    id: str
    url: str
    title: str
    relationship: str | None = None
    # The product behind it, as Jira names it: "com.atlassian.confluence".
    application: str | None = None


@dataclass(frozen=True, slots=True)
class Board:
    id: str
    name: str
    kind: str  # "scrum" | "kanban" | "unknown"
    filter_id: str | None
    # [{"name": ..., "status_ids": [...]}] in order.
    columns: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class SavedFilter:
    id: str
    name: str
    owner: str | None
    query: str  # JQL
    shared_with: tuple[Holder, ...] = ()


class JiraBackup(Backup, Protocol):
    def projects(self) -> Iterator[Project]: ...

    # Project id to the last number it gave, also to an issue since deleted or moved away.
    def last_numbers(self) -> dict[str, int]: ...

    def entrance(self) -> tuple[str, ...]:
        """The groups whose people may log in. Empty: the backup does not say who may, and
        nobody is taken to; it never means everybody."""
        ...

    def statuses(self) -> Iterator[Status]: ...
    def priorities(self) -> Iterator[NamedItem]: ...
    def resolutions(self) -> Iterator[NamedItem]: ...
    def fields(self) -> Iterator[Field]: ...
    def workflows(self) -> Iterator[Workflow]: ...
    def sprints(self) -> Iterator[NamedItem]: ...
    def boards(self) -> Iterator[Board]: ...
    def filters(self) -> Iterator[SavedFilter]: ...

    # By number.
    def issues(self, project_id: str) -> Iterator[Issue]: ...
    def comments(self, issue_id: str) -> Iterator[IssueComment]: ...
    def worklogs(self, issue_id: str) -> Iterator[Worklog]: ...
    def changes(self, issue_id: str) -> Iterator[Change]: ...
    def links(self) -> Iterator[IssueLink]: ...
    def remote_links(self, issue_id: str) -> Iterator[RemoteLink]: ...
    def attachments(self, issue_id: str) -> Iterator[Attachment]: ...
    def open_attachment(self, attachment_id: str) -> IO[bytes]: ...
