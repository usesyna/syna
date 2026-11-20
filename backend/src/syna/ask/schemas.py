import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from syna.ask.service import MAX_QUESTION_LENGTH, AskSource, Mode, Outcome
from syna.memory.models import FactOrigin, MemoryItem, MemoryKind
from syna.search.service import SearchFilters

Question = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_LENGTH)
]


class AskFilters(BaseModel):
    kind: list[MemoryKind] = Field(default_factory=list, description="Only these kinds.")
    source_type: list[str] = Field(default_factory=list, description="Only these sources.")
    since: AwareDatetime | None = Field(default=None, description="Happened at or after.")
    until: AwareDatetime | None = Field(default=None, description="Happened before.")
    verified: bool = Field(default=False, description="Only facts confirmed by a person.")

    def search_filters(self) -> SearchFilters:
        return SearchFilters(
            kinds=tuple(self.kind),
            source_types=tuple(self.source_type),
            since=self.since,
            until=self.until,
            verified_only=self.verified,
        )


class AskRequest(BaseModel):
    question: Question
    workspace_id: uuid.UUID | None = Field(
        default=None, description="Ask one workspace. Without it and `project_id`: every workspace."
    )
    project_id: uuid.UUID | None = Field(default=None, description="Ask one project.")
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="Continue a conversation: its scope applies (a different one is refused).",
    )
    mode: Mode = Field(
        default="answer", description="`sources_only`: the best passages, without a model."
    )
    filters: AskFilters = Field(default_factory=AskFilters)


SourceState = Literal["available", "restricted", "removed"]


class AskSourceOut(BaseModel):
    """A source of an answer. Only `available` sources carry anything but their state:
    the others are placeholders, with no title, number or count of what is hidden."""

    state: SourceState
    number: int | None = Field(default=None, description="What the answer cites, as [number].")
    item_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    kind: MemoryKind | None = None
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    title: str | None = None
    url: str | None = Field(default=None, description="Link to the item in its source.")
    page_id: uuid.UUID | None = Field(default=None, description="Set for a page: open it.")
    whiteboard_id: uuid.UUID | None = Field(
        default=None, description="Set for a whiteboard: open it. `page_id` is then null."
    )
    source_type: str | None = None
    level_rank: int | None = None
    origin: FactOrigin | None = None
    verified: bool | None = None
    occurred_at: datetime | None = None
    excerpt: str | None = Field(default=None, description="The passage the answer used.")

    @classmethod
    def of(cls, source: AskSource) -> Self:
        passage = source.passage
        return cls(
            state="available",
            number=source.number,
            item_id=passage.item_id,
            chunk_id=passage.chunk_id,
            kind=passage.kind,
            workspace_id=passage.workspace_id,
            project_id=passage.project_id,
            title=passage.title,
            url=passage.url,
            page_id=passage.page_id,
            whiteboard_id=passage.whiteboard_id,
            source_type=passage.source_type,
            level_rank=passage.level_rank,
            origin=passage.origin,
            verified=passage.verified,
            occurred_at=passage.occurred_at,
            excerpt=passage.text,
        )

    @classmethod
    def of_item(
        cls,
        item: MemoryItem,
        *,
        number: int,
        chunk_id: uuid.UUID,
        excerpt: str,
        page_id: uuid.UUID | None,
        whiteboard_id: uuid.UUID | None,
    ) -> Self:
        return cls(
            state="available",
            number=number,
            item_id=item.id,
            chunk_id=chunk_id,
            kind=item.kind,
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            title=item.title,
            url=item.url,
            page_id=page_id,
            whiteboard_id=whiteboard_id,
            source_type=item.source_type,
            level_rank=item.level_rank,
            origin=item.origin,
            verified=item.verified,
            occurred_at=item.occurred_at,
            excerpt=excerpt,
        )


class AskTurnOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    question: str
    mode: Mode
    outcome: Outcome = Field(
        description="`answered`, `not_covered` (the knowledge the asker can read does not "
        "answer it), `sources_only`, `no_model` (no chat model: the best passages instead), "
        "`provider_error` (see `retryable`)."
    )
    answer: str | None = Field(
        description="Plain text with citations like [1] that refer to `sources[].number`. "
        "Render it as text: it never contains links. Null when withheld or not applicable."
    )
    withheld: bool = Field(
        description="The answer relied on sources the asker can no longer access: only the "
        "question is shown."
    )
    sources: list[AskSourceOut]
    ceiling_limited: bool = Field(
        description="Some readable sources could not be used because of their "
        "confidentiality level (the external processing ceiling)."
    )
    workspaces_left_out: bool = Field(
        description="Sources of other workspaces were left out: their workspace uses another "
        "model provider."
    )
    retryable: bool = Field(description="`provider_error`: trying again may help.")
    model: str | None
    feedback: Literal["up", "down"] | None
    created_at: datetime
    query: str | None = Field(
        default=None,
        description="What was searched: the question, or a follow-up made standalone. Null "
        "for turns saved before it was kept.",
    )
    logged_unanswered: bool = Field(
        default=False,
        description="The question was counted in the workspace's unanswered questions, "
        "anonymously.",
    )
    stopped: bool = Field(
        default=False,
        description="The asker stopped the answer: `answer` is the text written until then, "
        "`sources` those it cites so far.",
    )


class AskStartEvent(BaseModel):
    """`start` event of the stream."""

    query: str = Field(description="What was searched (a follow-up is made standalone).")
    sources: list[AskSourceOut] = Field(description="The numbered sources given to the model.")


class AskTokenEvent(BaseModel):
    """`token` event of the stream: the next piece of the answer, already cleaned."""

    text: str


class AskStreamError(BaseModel):
    """`error` event of the stream, sent instead of `result` when Syna itself failed."""

    code: str = "ask.failed"
    detail: str = "The answer could not be completed: ask again."


class AskConversationUpdate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class AskConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    workspace_id: uuid.UUID | None = Field(description="Null: every workspace of the asker.")
    project_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class AskConversationDetail(AskConversationOut):
    turns: list[AskTurnOut]


class AskConversationPage(BaseModel):
    items: list[AskConversationOut]
    total: int


class AskFeedbackIn(BaseModel):
    vote: Literal["up", "down"] | None = Field(description="Null clears the vote.")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class AskPreferences(BaseModel):
    log_questions: bool = Field(
        description="Questions Ask Syna could not answer, and answers voted down, feed the "
        "knowledge health of the workspace, anonymously. Off: never."
    )


UnansweredKind = Literal["not_covered", "answered_badly"]
UnansweredStatus = Literal["open", "dismissed", "addressed"]


class AskUnansweredOut(BaseModel):
    """A question of the knowledge health feed. Who asked it is never recorded."""

    id: uuid.UUID
    kind: UnansweredKind
    question: str
    project_id: uuid.UUID | None = Field(description="Null: asked of the whole workspace.")
    count: int = Field(description="How many times it was asked (or voted down).")
    first_asked_at: datetime = Field(description="To the hour.")
    last_asked_at: datetime = Field(description="To the hour.")
    last_reason: str | None
    status: UnansweredStatus
    page_id: uuid.UUID | None = Field(
        description="The page that now answers it, when the caller can open it."
    )


class AskUnansweredPage(BaseModel):
    items: list[AskUnansweredOut]
    total: int


class AskUnansweredUpdate(BaseModel):
    status: UnansweredStatus
    page_id: uuid.UUID | None = Field(
        default=None, description="With `addressed`: the page that answers it."
    )


class AskSuggestionOut(BaseModel):
    title: str
    question: str = Field(
        description="A question about the page, built from its title, that finds the page."
    )
    item_id: uuid.UUID
    page_id: uuid.UUID | None
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the topic is a whiteboard: `page_id` is then null."
    )


class AskSuggestions(BaseModel):
    """Recently updated pages of the project, as topics to ask about. No model involved."""

    items: list[AskSuggestionOut]


# --- Proposals (agent mode) --------------------------------------------------------------

ProposalStatus = Literal[
    "pending", "applying", "applied", "discarded", "expired", "stale", "failed"
]
ProposalField = Literal["project", "level", "title"]


class AskProposalNamed(BaseModel):
    id: uuid.UUID
    name: str | None


class AskProposalTarget(BaseModel):
    """The existing content the write changes, or where a message goes."""

    kind: Literal["page", "database", "database_row", "whiteboard", "conversation"]
    id: uuid.UUID
    title: str | None


class AskProposalLevel(BaseModel):
    rank: int
    name: str


class AskProposalRoleCount(BaseModel):
    role: str
    count: int


class AskProposalClearanceCount(BaseModel):
    level_rank: int | None = Field(description="None for owners, whose clearance is unlimited.")
    level_name: str
    count: int


class AskProposalReaders(BaseModel):
    """Who will read what is written, counted: never who."""

    total: int
    by_role: list[AskProposalRoleCount]
    by_clearance: list[AskProposalClearanceCount]


class AskProposalTrashed(BaseModel):
    """What goes to the trash with the target."""

    pages: int = Field(default=0, description="Sub-pages of the page.")
    whiteboards: int = Field(default=0, description="Whiteboards under the page.")
    rows: list[AskProposalNamed] = Field(default_factory=list)


class AskProposalPreview(BaseModel):
    """What the person is shown before confirming. The exact content is in `arguments`."""

    action: Literal["create", "update", "trash", "post"]
    title: str | None = Field(description="The title of what is created, or of the target.")
    workspace: AskProposalNamed
    project: AskProposalNamed | None
    parent: AskProposalNamed | None = Field(
        description="The page a new page or whiteboard goes under."
    )
    target: AskProposalTarget | None
    level: AskProposalLevel | None = Field(description="Null for a direct conversation.")
    readers: AskProposalReaders
    current_markdown: str | None = Field(
        default=None, description="`update_page`: the page as it was when proposed."
    )
    base_version: int | None = Field(
        default=None, description="`update_page`: the version it is written over."
    )
    trashed: AskProposalTrashed | None = None


class AskProposalEdits(BaseModel):
    """Changes the person makes before confirming; only the fields of `editable`."""

    project_id: uuid.UUID | None = None
    level_rank: int | None = Field(default=None, ge=0, description="Never below `level_floor`.")
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
        | None
    ) = None


class AskProposalApply(BaseModel):
    edits: AskProposalEdits | None = None


class AskProposalOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    tool: str
    status: ProposalStatus
    restricted: bool = Field(
        description="The asker no longer reads what it was derived from or where it goes: "
        "only its status is shown."
    )
    arguments: dict[str, Any] | None = Field(
        description="What the tool is called with: the exact content written."
    )
    preview: AskProposalPreview | None
    editable: list[ProposalField]
    level_floor: int | None = Field(
        description="The highest level of what it was derived from: the lowest it may take."
    )
    result: dict[str, Any] | None = Field(
        description="`applied`: ids, links and versions of what was written; otherwise the "
        "`code` of the refusal."
    )
    expires_at: datetime
    decided_at: datetime | None
    created_at: datetime
