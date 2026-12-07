import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from syna.skills.content import (
    MAX_CONTENT_LENGTH,
    MAX_DRAFT_DESCRIPTION_LENGTH,
    MAX_FILE_BYTES,
    MAX_NAME_LENGTH,
    MAX_PATH_LENGTH,
    MAX_SLUG_LENGTH,
)
from syna.skills.models import SkillClient, SkillVersionState
from syna.workspaces.models import Role
from syna.workspaces.schemas import ContentMoveChange


def _without_nul(value: str) -> str:
    # PostgreSQL text cannot hold it: refused as invalid input rather than failing on write.
    if "\x00" in value:
        raise ValueError("NUL characters are not allowed")
    return value


WithoutNul = AfterValidator(_without_nul)
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_NAME_LENGTH), WithoutNul
]
Slug = Annotated[str, StringConstraints(max_length=MAX_SLUG_LENGTH), WithoutNul]
# Drafts accept a longer description: the 1024 limit is checked when it is proposed.
Description = Annotated[str, StringConstraints(max_length=MAX_DRAFT_DESCRIPTION_LENGTH), WithoutNul]
Body = Annotated[str, StringConstraints(max_length=MAX_FILE_BYTES), WithoutNul]
Path = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PATH_LENGTH), WithoutNul]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000), WithoutNul]
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
SearchText = Annotated[str, StringConstraints(max_length=200), WithoutNul]


class SkillFileIn(BaseModel):
    path: Path = Field(description="Relative to the skill folder, e.g. `scripts/check.py`.")
    content: str = Field(
        max_length=MAX_CONTENT_LENGTH,
        description="UTF-8 text, at most 100 KB once encoded; or an image (png, jpg, jpeg, "
        "gif, webp, matching the extension) as a data URI `data:<type>;base64,<bytes>` in "
        "standard base64, at most 512 KB decoded.",
    )


class SkillFileOut(BaseModel):
    path: str
    content: str = Field(description="The text, or for an image its data URI.")
    sha256: str = Field(description="Of the bytes: the decoded image for an image.")
    size: int = Field(description="In bytes, decoded for an image.")
    script: bool = Field(description="Code an agent can run.")
    binary: bool = Field(default=False, description="An image, carried as a data URI.")
    mime_type: str = "text/plain"


class SkillIssue(BaseModel):
    code: str = Field(
        description="`slug.unportable`, `name.missing`, `description.missing`, "
        "`description.too_long`, `description.markup`, `body.missing` or "
        "`script.not_mentioned`."
    )
    severity: Literal["error", "warning"] = Field(description="Errors block a proposal.")
    path: str | None = None


class SkillPerson(BaseModel):
    user_id: uuid.UUID
    name: str | None = Field(description="Null when the account no longer exists.")


class SkillVersionSummary(BaseModel):
    id: uuid.UUID
    number: int
    revision: int
    state: SkillVersionState
    content_hash: str
    note: str
    rollback_of_number: int | None = Field(description="The version this one brings back.")
    base_number: int | None = Field(description="The approved version it was compared with.")
    proposed_by: SkillPerson | None
    proposed_at: datetime
    reviewer: SkillPerson | None = Field(description="The admin the proposer asked.")
    decided_by: SkillPerson | None
    decided_at: datetime | None
    decision_note: str
    approved_hash: str | None
    suspended_at: datetime | None
    suspended_by: SkillPerson | None
    published: bool = Field(description="What clients receive now.")


class SkillVersionOut(SkillVersionSummary):
    skill_id: uuid.UUID
    shown_revision: int = Field(
        description="The revision whose content is returned: the current one unless asked."
    )
    slug: str
    name: str
    description: str
    body: str
    skill_md: str = Field(description="The rendered `SKILL.md`.")
    files: list[SkillFileOut]
    author_ids: list[uuid.UUID]


class SkillSummary(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    slug: str
    name: str
    description: str
    published_number: int | None = Field(description="The version clients receive, if any.")
    published_at: datetime | None
    suspended: bool = Field(description="The last approved version is suspended.")
    open_proposal: SkillVersionSummary | None = Field(
        description="The proposal in review or with changes requested."
    )
    has_unproposed_changes: bool = Field(
        description="The draft differs from the last version proposed or approved."
    )
    updated_at: datetime
    trashed_at: datetime | None
    role: Role = Field(description="Role of the caller in the project.")


class SkillOut(SkillSummary):
    draft_revision: int = Field(description="Pass it as `expected_revision` to save the draft.")
    draft_hash: str
    body: str
    skill_md: str
    files: list[SkillFileOut]
    issues: list[SkillIssue] = Field(description="What a proposal of the draft would check.")
    file_changes: list["SkillFileChange"] = Field(
        description="The draft against the last approved version, scripts first, "
        "unchanged files included."
    )
    created_by_id: uuid.UUID | None
    created_at: datetime
    duplicated_from_id: uuid.UUID | None


class SkillImported(SkillOut):
    skipped: list[str] = Field(
        default_factory=list,
        description="Paths in the zip left out on purpose: `__pycache__` folders, `.pyc` and "
        "`.pyo` files, `.DS_Store` and macOS resource forks.",
    )


class SkillDraftRevisionSummary(BaseModel):
    revision: int = Field(description="The `draft_revision` the save made.")
    editor: SkillPerson | None
    saved_at: datetime


class SkillDraftRevisionOut(SkillDraftRevisionSummary):
    slug: str
    name: str
    description: str
    body: str
    skill_md: str
    files: list[SkillFileOut]


class SkillCreate(BaseModel):
    name: Name = Field(min_length=1)
    slug: Slug | None = Field(
        default=None,
        description="The name agents know it by, derived from `name` when omitted. Only "
        "someone who reads every level of the workspace chooses it (403 "
        "`skill.slug_choice_not_allowed`): for anyone else the derived one carries a random "
        "suffix, so that taken or free tells nothing about skills they cannot read.",
    )
    description: Description = ""
    body: Body = ""
    files: list[SkillFileIn] = Field(default_factory=list)
    level_rank: int | None = Field(
        default=None,
        description="Defaults to the default level of the project, never below it.",
    )


class SkillDraftUpdate(BaseModel):
    """A save of the draft. Omitted fields stay as they are."""

    expected_revision: int = Field(
        description="The `draft_revision` the change starts from: 409 `skill.draft_conflict` "
        "when somebody saved in between."
    )
    name: Name | None = Field(default=None, min_length=1)
    slug: Slug | None = Field(
        default=None,
        description="Fixed once a version is approved. Changed only by someone who reads every "
        "level of the workspace (403 `skill.slug_choice_not_allowed`).",
    )
    description: Description | None = None
    body: Body | None = None
    put_files: list[SkillFileIn] = Field(
        default_factory=list, description="Files to add or replace."
    )
    delete_paths: list[Path] = Field(default_factory=list, description="Files to remove.")


class SkillPropose(BaseModel):
    expected_revision: int | None = Field(
        default=None, description="The `draft_revision` the proposer saw, to propose nothing else."
    )
    note: Note = Field(default="", description="What changes, for the reviewer and the history.")
    reviewer_id: uuid.UUID | None = Field(
        default=None, description="An admin of the project to ask, an author included."
    )


class SkillRollback(BaseModel):
    version_id: uuid.UUID = Field(description="An approved version of the skill to bring back.")
    note: Note = Field(default="", description="Why it is brought back.")
    reviewer_id: uuid.UUID | None = None


class SkillDecision(BaseModel):
    content_hash: Hash = Field(
        description="The `content_hash` the reviewer saw: 409 `skill.content_changed` when "
        "the proposal changed since."
    )
    note: Note = ""


class SkillSeen(BaseModel):
    path: Path
    sha256: Hash | None = Field(
        description="The `sha256` of the file as reviewed; null for a removed file."
    )
    old_sha256: Hash | None = Field(
        description="The `old_sha256` it was compared with as reviewed; null when it was "
        "compared with nothing. 409 `skill.content_changed` when either side changed since: "
        "a suspension compares an open proposal with nothing."
    )
    seen: bool = True


class SkillCommentIn(BaseModel):
    revision: int = Field(
        description="The revision of the proposal the comment is written on: 409 "
        "`skill.content_changed` when it was revised since."
    )
    path: Path
    line: int | None = Field(default=None, ge=1, description="A line of the proposed file.")
    body: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000), WithoutNul
    ]


class SkillCommentOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    revision: int
    path: str
    line: int | None
    body: str
    author: SkillPerson | None
    created_at: datetime


class SkillHint(BaseModel):
    kind: Literal["files", "network", "programs"]
    line: int
    match: str


class SkillFileChange(BaseModel):
    path: str
    status: Literal["added", "modified", "removed", "unchanged"]
    sha256: str | None = Field(description="Of the new content; null once removed.")
    old_sha256: str | None
    script: bool
    added: int
    removed: int
    diff: str = Field(description="Unified diff; empty when unchanged and for an image.")
    binary: bool = Field(default=False, description="An image on either side: no diff.")
    mime_type: str = "text/plain"
    size: int | None = Field(default=None, description="Bytes of the new content.")
    old_size: int | None = None
    image: str | None = Field(
        default=None, description="For an image: the new content as its data URI."
    )
    old_image: str | None = Field(
        default=None, description="For an image: the old content as its data URI."
    )
    hints: list[SkillHint] = Field(
        default_factory=list,
        description="For scripts: what it seems to touch, read from its text. A hint, not a "
        "guarantee.",
    )


class SkillReviewFile(SkillFileChange):
    seen: bool = Field(description="The caller marked this exact content as seen.")


class SkillReview(BaseModel):
    version: SkillVersionSummary
    skill_id: uuid.UUID
    name: str
    base_name: str | None = Field(description="The display name of the compared version.")
    files: list[SkillReviewFile] = Field(description="Changed files only, scripts first.")
    unchanged: list[str]
    comments: list[SkillCommentOut]
    can_approve: bool
    blockers: list[str] = Field(
        description="Why the caller cannot approve now: `not_open`, `not_admin`, "
        "`browser_session_required`, `unseen_files`."
    )
    unseen: list[str] = Field(description="Changed files the caller has not marked as seen.")
    is_author: bool = Field(
        default=False, description="The caller wrote this version: they may withdraw it."
    )
    eligible_reviewers: list[SkillPerson] = Field(
        description="Admins of the project who can approve it, its authors included."
    )


class SkillDiff(BaseModel):
    from_number: int | None
    to_number: int | None = Field(description="Null when comparing with the draft.")
    from_name: str | None = Field(
        description="The display name on the old side; null when comparing with nothing. "
        "It is part of what an approval covers, though no file holds it."
    )
    to_name: str
    files: list[SkillFileChange]


class SkillTrashed(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    slug: str
    level_rank: int
    trashed_at: datetime
    purge_at: datetime


class SkillDuplicate(BaseModel):
    project_id: uuid.UUID = Field(description="A project of the same workspace.")
    slug: Slug | None = Field(
        default=None,
        description="Defaults to the slug of the skill, with a random suffix unless the caller "
        "reads every level of the workspace; only they choose one.",
    )
    dry_run: bool = False
    confirm_widening: bool = False


class SkillDuplicated(BaseModel):
    skill: SkillOut | None = Field(description="Null on a dry run.")
    move_change: ContentMoveChange = Field(description="Who gains access through the copy.")


class SkillUsageReport(BaseModel):
    client: SkillClient
    installation_id: Annotated[str, StringConstraints(max_length=64), WithoutNul] = ""
    content_hash: Hash


class SkillUsageEntry(BaseModel):
    user: SkillPerson
    client: SkillClient
    installation_id: str
    version_number: int | None = Field(description="Null when the content is no known version.")
    reported_at: datetime
    behind: bool = Field(description="Content other than what is published now.")


class SkillUsageOut(BaseModel):
    published_number: int | None
    entries: list[SkillUsageEntry] = Field(
        description="Admins see everybody; other members only themselves. Only Claude Code "
        "reports what it has; a Claude.ai zip is known only as downloaded; MCP clients always "
        "get the published version and do not appear."
    )


class SkillActivity(BaseModel):
    id: uuid.UUID
    occurred_at: datetime
    action: str
    actor: SkillPerson | None
    metadata: dict[str, Any]


SkillOut.model_rebuild()
SkillImported.model_rebuild()
