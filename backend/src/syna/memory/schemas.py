import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from syna.config import get_settings
from syna.limits import REVIEW_COUNT_MAX
from syna.memory import derivations
from syna.memory.access import EvidenceReference, Reference, ReferenceState
from syna.memory.content import excerpt, shown_metadata
from syna.memory.models import (
    FactOrigin,
    MemoryItem,
    MemoryKind,
    MemoryReport,
    ReportReason,
    ReportStatus,
    ReviewStatus,
    mirrored,
)
from syna.memory.types import AudienceChange, ReviewDecision, UpsertOutcome

MAX_BODY_LENGTH = 1_000_000
MAX_BATCH_SIZE = 100

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Body = Annotated[str, StringConstraints(min_length=1, max_length=MAX_BODY_LENGTH)]
Url = Annotated[str, StringConstraints(min_length=1, max_length=2048)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ClientName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ItemType = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]


# --- Items ------------------------------------------------------------------


class AuthorOut(BaseModel):
    name: str | None
    external_id: str | None = Field(description="Identifier of the author in the source.")
    user_id: uuid.UUID | None = Field(description="Set when the author is a user of Syna.")

    @classmethod
    def of(cls, item: MemoryItem, name: str | None) -> Self | None:
        """``name``: as the caller may read it (``syna.workspaces.people.authors``)."""
        if not (name or item.author_external_id or item.author_user_id):
            return None
        return cls(name=name, external_id=item.author_external_id, user_id=item.author_user_id)


class ProvenanceOut(BaseModel):
    """Who wrote the item into the memory."""

    user_id: uuid.UUID | None
    token_id: uuid.UUID | None = Field(description="Set when written with an access token.")
    client_name: str | None


class LabelOrigin(BaseModel):
    """Who put a label on an item: a person, a rule, or nobody known (it came with the source)."""

    kind: Literal["person", "rule", "unknown"]
    user_id: uuid.UUID | None = Field(default=None, description="Set for a person.")
    rule_id: uuid.UUID | None = Field(
        default=None, description="Set for a rule the caller can read; null for any other."
    )
    rule_name: str | None = Field(default=None, description="Set with `rule_id`.")


def rule_ids_of(item: MemoryItem) -> set[uuid.UUID]:
    """The rules that put labels on the item."""
    return {
        uuid.UUID(origin["rule_id"])
        for label, origin in item.label_origins.items()
        if label in item.labels and "rule_id" in origin
    }


def _label_origin(
    origin: dict[str, str] | None, rule_names: Mapping[uuid.UUID, str]
) -> LabelOrigin:
    if origin is None:
        return LabelOrigin(kind="unknown")
    if "user_id" in origin:
        return LabelOrigin(kind="person", user_id=uuid.UUID(origin["user_id"]))
    rule_id = uuid.UUID(origin["rule_id"])
    if rule_id in rule_names:
        return LabelOrigin(kind="rule", rule_id=rule_id, rule_name=rule_names[rule_id])
    return LabelOrigin(kind="rule")


class MemoryItemOut(BaseModel):
    id: uuid.UUID
    kind: MemoryKind
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None = Field(
        description="Set when only the participants of a private conversation can read the item."
    )
    source_type: str = Field(description="A connector key, or ingest, manual, mcp, page.")
    connection_id: uuid.UUID | None
    external_id: str | None
    url: str | None
    item_type: str
    title: str | None
    summary: str | None
    excerpt: str = Field(description="The beginning of the body.")
    author: AuthorOut | None
    labels: list[str]
    label_origins: dict[str, LabelOrigin] = Field(description="For each label, who put it there.")
    metadata: dict[str, Any]
    occurred_at: datetime
    source_created_at: datetime | None
    source_updated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    parent_id: uuid.UUID | None = Field(
        description="The item this one replies to, only when the caller can read it."
    )
    provenance: ProvenanceOut
    origin: FactOrigin | None = Field(description="Facts only: auto-extracted or written by hand.")
    review_status: ReviewStatus | None = Field(description="Facts only.")
    review_revision: str | None = Field(
        description="The revision of the fact's title, body and a change of its evidence."
    )
    verified: bool = Field(description="Confirmed by a human.")
    verified_by_id: uuid.UUID | None
    verified_at: datetime | None
    evidence_changed: bool = Field(
        description="The evidence was edited after the fact was derived or last verified."
    )
    evidence_lost: bool = Field(description="Some of the evidence was removed for good.")
    trashed_at: datetime | None
    purge_at: datetime | None = Field(description="When an item in the trash is removed for good.")

    @classmethod
    def of(
        cls,
        item: MemoryItem,
        *,
        author_name: str | None,
        parent_shown: bool = False,
        rule_names: Mapping[uuid.UUID, str] | None = None,
        **extra: Any,
    ) -> Self:
        """``author_name``: as the caller may read it (``syna.workspaces.people.authors``).

        ``parent_shown``: the caller can read the parent, so its id may be given.

        ``rule_names``: the rules the caller can read; any other rule is not named.
        """
        retention = timedelta(days=get_settings().trash_retention_days)
        return cls(
            id=item.id,
            kind=item.kind,
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            level_rank=item.level_rank,
            audience_id=item.audience_id,
            source_type=item.source_type,
            connection_id=item.connection_id,
            external_id=item.external_id,
            url=item.url,
            item_type=item.item_type,
            title=item.title,
            summary=item.summary,
            excerpt=excerpt(item.body),
            author=AuthorOut.of(item, author_name),
            labels=item.labels,
            label_origins={
                label: _label_origin(item.label_origins.get(label), rule_names or {})
                for label in item.labels
            },
            metadata=shown_metadata(item.meta),
            occurred_at=item.occurred_at,
            source_created_at=item.source_created_at,
            source_updated_at=item.source_updated_at,
            created_at=item.created_at,
            updated_at=item.updated_at,
            parent_id=item.parent_id if parent_shown else None,
            provenance=ProvenanceOut(
                user_id=item.created_by_user_id,
                token_id=item.created_by_token_id,
                client_name=item.client_name,
            ),
            origin=item.origin,
            review_status=item.review_status,
            review_revision=item.review_revision,
            verified=item.verified,
            verified_by_id=item.verified_by_id,
            verified_at=item.verified_at,
            evidence_changed=item.evidence_changed,
            evidence_lost=item.evidence_lost,
            trashed_at=item.trashed_at,
            purge_at=item.trashed_at + retention if item.trashed_at else None,
            **extra,
        )


class DerivedSource(BaseModel):
    """An item a summary was derived from. Only sources the caller can read are listed."""

    item_id: uuid.UUID
    kind: MemoryKind
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    title: str | None
    source_type: str
    item_type: str
    url: str | None = Field(description="Link to the item in its source.")
    page_id: uuid.UUID | None = Field(description="Set when the source is a page: open it.")
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the source is a whiteboard: open it."
    )

    @classmethod
    def of(cls, item: MemoryItem) -> Self:
        page_id, whiteboard_id = mirrored(item)
        return cls(
            item_id=item.id,
            kind=item.kind,
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            title=item.title,
            source_type=item.source_type,
            item_type=item.item_type,
            url=item.url,
            page_id=page_id,
            whiteboard_id=whiteboard_id,
        )


class SummarySignals(BaseModel):
    """What a reader is told of a summary (a fact or a page): what it was derived from and
    whether it may no longer hold. Every reader sees both flags."""

    needs_redo: bool = Field(
        default=False,
        description="Someone (a person or an agent) says it must be written again. A signal, "
        "never a verification.",
    )
    possibly_stale: bool = Field(
        default=False,
        description="A source changed after the summary was written or last confirmed.",
    )
    derived_from: list[DerivedSource] = Field(
        default_factory=list, description="The sources it was written from that the caller reads."
    )

    @staticmethod
    def fields(shown: derivations.Shown | None) -> dict[str, Any]:
        if shown is None:
            return {}
        return {
            "needs_redo": shown.needs_redo,
            "possibly_stale": shown.possibly_stale,
            "derived_from": [DerivedSource.of(item) for item in shown.derived_from],
        }


class SummaryOut(SummarySignals):
    """A page or a fact as a summary: its sources, a redo request and whether it may be
    stale."""

    item_id: uuid.UUID | None = Field(
        default=None,
        description="The memory item: the fact, or the mirror of the page (null until it "
        "is indexed).",
    )
    redo_note: str | None = Field(
        default=None, description="Why a redo was asked, as written by whoever asked: data."
    )
    redo_requested_by_agent: bool | None = None
    redo_requested_at: datetime | None = None
    revision: str = Field(
        description="What the caller is shown, as a token: give it back to confirm the "
        "summary, so that a redo asked or a source changed since is never confirmed unseen."
    )

    @classmethod
    def of(cls, item_id: uuid.UUID | None, shown: derivations.Shown | None) -> Self:
        if shown is None:
            return cls(item_id=item_id, revision=derivations.Shown().revision)
        return cls(
            item_id=item_id,
            revision=shown.revision,
            redo_note=shown.redo_note,
            redo_requested_by_agent=shown.redo_requested_by_agent,
            redo_requested_at=shown.redo_requested_at,
            **SummarySignals.fields(shown),
        )


class SummarySourcesUpdate(BaseModel):
    source_ids: list[uuid.UUID] = Field(
        max_length=derivations.MAX_SOURCES,
        description="Every item the page or the fact was derived from (memory item ids). "
        "Links to items the caller cannot read are kept.",
    )
    revision: str | None = Field(
        default=None,
        max_length=64,
        description="The `revision` of the summary the list was edited from: refused (409) "
        "when it changed since, so that an edit never replaces sources added meanwhile.",
    )


class SummaryConfirm(BaseModel):
    revision: str = Field(
        max_length=64, description="The `revision` of the summary the person was shown."
    )


class PageVerify(BaseModel):
    summary_revision: str | None = Field(
        default=None,
        max_length=64,
        description="The `revision` of the page as a summary, as the person was shown it: "
        "verifying then confirms it too. Refused (409) when it changed since. Without it, "
        "the page keeps its redo request and possibly stale flag.",
    )


class RedoRequest(BaseModel):
    note: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, max_length=derivations.MAX_NOTE_LENGTH)
        ]
        | None
    ) = Field(default=None, description="What must change, for whoever rewrites it.")


class RelatedItem(BaseModel):
    """An item referenced by another one.

    Only an ``available`` reference has fields. ``restricted`` stands for
    everything the caller cannot access and ``removed`` for what was deleted:
    each appears at most once in a list, whatever the number of items behind it.
    """

    state: ReferenceState
    id: uuid.UUID | None = None
    kind: MemoryKind | None = None
    project_id: uuid.UUID | None = None
    level_rank: int | None = None
    source_type: str | None = None
    item_type: str | None = None
    title: str | None = None
    excerpt: str | None = None
    url: str | None = None
    origin: FactOrigin | None = None
    verified: bool | None = None
    changed: bool | None = Field(
        default=None,
        description="Evidence only: its content changed since the fact was derived.",
    )
    from_scan: bool | None = Field(
        default=None,
        description="Evidence only: its text was read from a scan or a photo, where letters and "
        "digits may be wrong.",
    )

    @classmethod
    def of(
        cls,
        reference: Reference,
        *,
        changed: bool | None = None,
        from_scan: bool | None = None,
    ) -> Self:
        item = reference.item
        if item is None:
            return cls(state=reference.state)
        return cls(
            state=reference.state,
            id=item.id,
            kind=item.kind,
            project_id=item.project_id,
            level_rank=item.level_rank,
            source_type=item.source_type,
            item_type=item.item_type,
            title=item.title,
            excerpt=excerpt(item.body),
            url=item.url,
            origin=item.origin,
            verified=item.verified if item.kind is MemoryKind.FACT else None,
            changed=changed,
            from_scan=from_scan,
        )

    @classmethod
    def of_evidence(cls, evidence: EvidenceReference) -> Self:
        return cls.of(evidence.reference, changed=evidence.changed, from_scan=evidence.from_scan)


class ItemCan(BaseModel):
    """What the caller may do with the item, by the rules the actions themselves apply."""

    edit: bool = Field(
        description="Change its text: not an item imported by a connection or a mirror of a page."
    )
    change_level: bool = Field(
        description=(
            "Change its level: raise it within their clearance, or lower it explicitly. "
            "Not a mirror of a page."
        )
    )
    trash: bool = Field(description="Move it to the trash. Not a mirror of a page.")
    restore: bool = Field(description="Take it out of the trash.")
    purge: bool = Field(
        description="Delete it for good: not offered to anyone, the trash is emptied after 30 days."
    )
    verify: bool = Field(
        description="Mark it as confirmed (or take the mark back): approved facts."
    )


class MemoryItemDetail(MemoryItemOut):
    can: ItemCan
    body: str
    body_format: str
    parent: RelatedItem | None = Field(description="The item this one replies to.")
    evidence: list[RelatedItem] = Field(description="Facts: the items the fact was derived from.")
    facts: list[RelatedItem] = Field(description="Sources and pages: the facts derived from it.")


class MemoryPage(BaseModel):
    items: list[MemoryItemOut]
    next_cursor: str | None = Field(
        description="Pass it as `cursor` to get the next page. Null on the last page."
    )


class ItemConditions(BaseModel):
    """What the items must be, without a search: what a bulk move can select."""

    model_config = ConfigDict(extra="forbid")

    level_rank: int | None = Field(
        default=None, ge=0, description="Items at exactly this confidentiality level."
    )
    kind: MemoryKind | None = None
    source_type: str | None = None
    item_type: str | None = None
    author: str | None = Field(default=None, description="Display name, case-insensitive.")
    author_user_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = Field(default=None, description="Replies to this item.")
    since: AwareDatetime | None = Field(default=None, description="Occurred at or after.")
    until: AwareDatetime | None = Field(default=None, description="Occurred before.")
    review_status: ReviewStatus | None = Field(
        default=None,
        description=(
            "Facts with this status. Pending and rejected facts are listed only in the projects "
            "the caller can edit."
        ),
    )
    verified: bool | None = Field(default=None, description="Facts confirmed by a human, or not.")
    label: str | None = Field(default=None, description="Items with this label (exact match).")


class ItemMatch(ItemConditions):
    q: str | None = Field(
        default=None,
        max_length=500,
        description=(
            "Words to look for, through the search: every word must match, the best matches "
            "come first instead of the most recent, and the other filters apply. Only what the "
            "search reads is found, so combined with `review_status` it is `approved`."
        ),
    )


class ItemFilters(ItemMatch):
    model_config = ConfigDict(extra="ignore")

    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class MoveDestination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_project_id: uuid.UUID


class MoveImportedItems(MoveDestination):
    """Exactly one selection: these items, every import matching the filters, or every
    import of a connection, in the project the move is from."""

    item_ids: set[uuid.UUID] | None = Field(default=None, min_length=1)
    # No search: it finds the best matches, not every one, and a move would leave some behind.
    filters: ItemConditions | None = None
    connection_id: uuid.UUID | None = None
    level_rank: int | None = Field(
        default=None,
        description=(
            "The lowest level the moved items end at, as a routing rule asks: one below is "
            "raised to it, none goes down."
        ),
    )

    @model_validator(mode="after")
    def one_selection(self) -> Self:
        if (
            sum(value is not None for value in (self.item_ids, self.filters, self.connection_id))
            != 1
        ):
            raise ValueError("Choose exactly one of item_ids, filters, or connection_id")
        return self


class ItemsMoved(BaseModel):
    moved: int = Field(description="Imported items, descendants and derived facts moved.")


class PageFilters(BaseModel):
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["note", "fact"] = Field(
        default="note", description="A note is a source item written by hand."
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Required, except for a fact with evidence: it lives with it."
    )
    title: Title | None = None
    body: Body
    level_rank: int | None = Field(
        default=None,
        description=(
            "Defaults to the level of the project or, for a fact, to the highest level of its "
            "evidence, below which it cannot go."
        ),
    )
    evidence_ids: list[uuid.UUID] = Field(
        default=[], max_length=50, description="Facts only: the items the fact comes from."
    )
    url: Url | None = Field(default=None, description="Notes only.")
    labels: list[Label] = Field(default=[], max_length=50)

    @model_validator(mode="after")
    def _fields_match_the_kind(self) -> Self:
        if self.kind == "note":
            if self.project_id is None:
                raise ValueError("project_id is required for a note")
            if self.evidence_ids:
                raise ValueError("Only a fact has evidence")
        elif self.url is not None:
            raise ValueError("Only a note has a URL")
        return self


class ItemUpdate(BaseModel):
    """Only the fields present in the body change. A null title or URL clears it."""

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    body: Body | None = None
    url: Url | None = None
    labels: list[Label] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _body_and_labels_are_not_null(self) -> Self:
        for field in ("body", "labels"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class MemoryLevelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level_rank: int
    lowering: bool = Field(
        default=False,
        description=(
            "Must be true to lower the level: it widens the audience and is recorded in the "
            "audit log. Preview the change first."
        ),
    )


class AudienceOut(BaseModel):
    """How many people can read the item before and after a level change."""

    from_level_rank: int
    to_level_rank: int
    before: int
    after: int
    gained: int = Field(description="People who gain access; negative when the level is raised.")

    @classmethod
    def of(cls, change: AudienceChange) -> Self:
        return cls(
            from_level_rank=change.from_level_rank,
            to_level_rank=change.to_level_rank,
            before=change.before,
            after=change.after,
            gained=change.gained,
        )


class LevelChangeOut(BaseModel):
    item: MemoryItemOut
    audience: AudienceOut


# --- Review -----------------------------------------------------------------


class ReportOut(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    reason: ReportReason
    note: str | None
    status: ReportStatus
    reporter_id: uuid.UUID | None
    created_at: datetime
    resolved_by_id: uuid.UUID | None
    resolved_at: datetime | None

    @classmethod
    def of(cls, report: MemoryReport) -> Self:
        return cls.model_validate(report, from_attributes=True)


class ReportCreate(BaseModel):
    reason: ReportReason
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


class ReportResolve(BaseModel):
    resolution: Literal[ReportStatus.RESOLVED, ReportStatus.DISMISSED]


class ReviewEntry(BaseModel):
    """Something waiting for an editor: a pending fact, or an item somebody reported."""

    item: MemoryItemOut
    body: str
    evidence: list[RelatedItem] = Field(description="With an excerpt of each item.")
    reports: list[ReportOut] = Field(description="Open reports on the item.")


class ReviewPage(BaseModel):
    items: list[ReviewEntry]
    next_cursor: str | None


class ScopeFilters(BaseModel):
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class ReviewCount(BaseModel):
    count: int = Field(description=f"Entries waiting in the inbox, at most {REVIEW_COUNT_MAX}.")


class ReviewRequest(BaseModel):
    decision: ReviewDecision
    review_revision: str | None = Field(
        default=None, description="Required for approval. Use the revision you reviewed."
    )
    title: Title | None = Field(
        default=None, description="Correct the title before deciding. Use null to clear it."
    )
    body: Body | None = Field(default=None, description="Correct the text before deciding.")


class ReviewBatchItem(ReviewRequest):
    item_id: uuid.UUID


class ReviewBatch(BaseModel):
    decisions: list[ReviewBatchItem] = Field(min_length=1, max_length=MAX_BATCH_SIZE)
    safe_only: bool = Field(
        default=False,
        description="Only approve pending facts with readable, unchanged evidence and no reports.",
    )


class ReviewBatchOutcome(BaseModel):
    item_id: uuid.UUID
    ok: bool
    item: MemoryItemOut | None = None
    error: str | None = Field(default=None, description="Why this decision was not applied.")


class ReviewBatchResult(BaseModel):
    results: list[ReviewBatchOutcome]


class VerifiedUpdate(BaseModel):
    verified: bool
    summary_revision: str | None = Field(
        default=None,
        max_length=64,
        description="The `revision` of the fact as a summary, as the person was shown it: "
        "verifying then confirms it against its evidence too, and clears a redo asked of it. "
        "Refused (409) when it changed since. Without it, the fact keeps every flag.",
    )


# --- Ingest -----------------------------------------------------------------


class IngestItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    title: Title
    body: Body = Field(description="Text or Markdown.")
    external_id: Annotated[str, StringConstraints(min_length=1, max_length=512)] | None = Field(
        default=None,
        description=(
            "Your identifier of the item. Sending it again updates the item you ingested before "
            "instead of creating another one."
        ),
    )
    url: Url | None = None
    item_type: ItemType = "document"
    metadata: dict[str, JsonValue] = {}
    level_rank: int | None = Field(
        default=None,
        description=(
            "Defaults to the level of the project; never above your clearance. Ignored when the "
            "item already exists: ingesting never changes a level."
        ),
    )


class IngestRequest(IngestItem):
    client_name: ClientName | None = Field(
        default=None, description="Name of the program that sends the item, kept as provenance."
    )


class IngestBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_name: ClientName | None = None
    items: list[IngestItem] = Field(min_length=1, max_length=MAX_BATCH_SIZE)


class IngestResult(BaseModel):
    outcome: UpsertOutcome
    item: MemoryItemOut


class IngestBatchResult(BaseModel):
    results: list[IngestResult]


# --- Personal memory ----------------------------------------------------------

PersonalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class PersonalMemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID = Field(description="The workspace whose Ask remembers it.")
    text: PersonalText = Field(description="What to remember about you, in your own words.")


class PersonalMemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: PersonalText


class PersonalMemoryOut(BaseModel):
    """Something Syna remembers about you: only you read it."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    workspace_name: str
    text: str
    created_at: datetime
    updated_at: datetime
