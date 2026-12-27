import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from syna.ask import who
from syna.ask.service import (
    MAX_QUESTION_LENGTH,
    AskSource,
    Mode,
    Outcome,
    ToolSource,
    source_verification,
)
from syna.contradictions.models import Resolution
from syna.databases.query import MAX_SORTS
from syna.memory.models import FactOrigin, MemoryItem, MemoryKind
from syna.memory.schemas import AuthorOut, SummarySignals
from syna.pages.models import VerificationState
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


class AskUnsavedView(BaseModel):
    """What the asker changed in the view on their screen and did not save; a part left out
    is as the view has it, and null takes off its filter or grouping."""

    model_config = ConfigDict(extra="forbid")

    filter: dict[str, Any] | None = None
    sorts: list[dict[str, str]] | None = Field(default=None, max_length=MAX_SORTS)
    group_by: str | None = Field(default=None, max_length=64)


class AskDatabase(BaseModel):
    """The database on the asker's screen: ids only."""

    id: uuid.UUID
    view_id: uuid.UUID | None = None
    row_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=50, description="The rows selected in its table."
    )
    unsaved: AskUnsavedView | None = None


class AskShownRows(BaseModel):
    """`view` event of agent mode, and kept with its step: a filter, sorts or a grouping to put
    on the asker's own screen. Nothing is saved in the view."""

    database_id: uuid.UUID
    view_id: uuid.UUID | None = None
    changes: list[Literal["filter", "sorts", "group_by"]] = Field(
        description="What takes the place of the view's own; the rest stays as it is."
    )
    filter: dict[str, Any] | None = None
    sorts: list[dict[str, str]] = Field(default_factory=list)
    group_by: str | None = None
    unsaved: dict[str, Any] = Field(
        default_factory=dict,
        description="What was unsaved in the view when it was asked, as in `AskUnsavedView`: the "
        "rows shown are those of the view with this, then `changes`.",
    )


class AskAvailability(BaseModel):
    agent: bool = Field(
        description="Questions here can be answered in agent mode: a chat model that accepts "
        "tools is set up, and the instance allows it."
    )


RequestMode = Literal["agent", "answer", "sources_only"]
# How a saved turn was answered.
TurnMode = Literal["answer", "sources_only", "agent"]
# Told with a turn: ``agent_unavailable``, the model refused tools and it was answered
# from retrieved passages instead; ``agent_disabled``, the instance admin switched agent
# mode off, so it was answered in answer mode.
Notice = Literal["agent_unavailable", "agent_disabled"]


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
    mode: RequestMode | None = Field(
        default=None,
        description="`sources_only`: the best passages, without a model. `answer`: answer "
        "from retrieved passages only. Omitted or `agent`: agent mode when it is available "
        "(`/ask/stream` from a browser session, a conversation of one workspace or project, "
        "no filters, a chat model that accepts tools), answer mode otherwise.",
    )
    filters: AskFilters = Field(default_factory=AskFilters)
    database: "AskDatabase | None" = Field(
        default=None,
        description="The database the question is asked from, in agent mode: the assistant "
        "knows which one it is and can show rows in its table (`view` events).",
    )

    def answer_mode(self) -> Mode:
        """The mode of the answer pipeline (``syna.ask.service``) for this request."""
        return "sources_only" if self.mode == "sources_only" else "answer"


SourceState = Literal["available", "restricted", "removed"]


class AskSourceOut(SummarySignals):
    """A readable source of an answer. A summary flagged as needing a redo or possibly stale
    is cited as unverified and possibly outdated; `derived_from` lists the sources it was
    written from that the asker reads."""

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
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="Agent mode: set when the source is a conversation a tool read: open it.",
    )
    source_type: str | None = None
    level_rank: int | None = None
    origin: FactOrigin | None = None
    verified: bool | None = None
    verification_state: VerificationState | None = None
    occurred_at: datetime | None = None
    dated_at: datetime | None = Field(
        default=None,
        description="When it was written or last changed where it comes from. Null when that is "
        "not known: `occurred_at` is then when it was added.",
    )
    from_scan: bool = Field(
        default=False,
        description="The text was read from a scan or a photo: letters and digits may be wrong.",
    )
    changed_since: bool = Field(
        default=False,
        description="Its text changed after the answer: `excerpt` and `dated_at` are of the "
        "version the answer used, and the date is null when it is not known.",
    )
    excerpt: str | None = Field(default=None, description="The passage the answer used.")

    @classmethod
    def of(cls, source: AskSource) -> Self:
        passage = source.passage
        if isinstance(passage, ToolSource):
            return cls.of_tool(passage, source.number, passage.text)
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
            verification_state=source_verification(
                passage.page_verification, passage.kind, passage.verified
            ),
            occurred_at=passage.occurred_at,
            excerpt=passage.text,
        )

    @classmethod
    def of_tool(cls, passage: ToolSource, number: int, excerpt: str | None) -> Self:
        """A source a tool gave the model in agent mode."""
        return cls(
            state="available",
            number=number,
            item_id=passage.item_id if passage.kind == "memory_item" else None,
            kind=passage.memory_kind,
            workspace_id=passage.workspace_id,
            project_id=passage.project_id,
            title=passage.title,
            url=passage.url,
            page_id=passage.page_id,
            whiteboard_id=passage.whiteboard_id,
            conversation_id=passage.conversation_id,
            source_type=passage.source_type,
            level_rank=passage.level_rank,
            origin=passage.origin,
            verified=passage.verified,
            verification_state=source_verification(
                passage.page_verification, passage.memory_kind, passage.verified
            ),
            occurred_at=passage.occurred_at,
            excerpt=excerpt or None,
        )

    @classmethod
    def of_item(
        cls,
        item: MemoryItem,
        *,
        number: int,
        chunk_id: uuid.UUID | None,
        excerpt: str | None,
        page_id: uuid.UUID | None,
        whiteboard_id: uuid.UUID | None,
        page_verification: VerificationState | None = None,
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
            verification_state=source_verification(page_verification, item.kind, item.verified),
            occurred_at=item.occurred_at,
            excerpt=excerpt,
        )


class AskStepOut(BaseModel):
    """A tool the assistant called in agent mode. Nothing of what it returned is kept."""

    tool: str
    label: str = Field(description="What the tool does, in a few words (English).")
    summary: str | None = Field(
        description="A short summary of its arguments (ids, search words). Null while the "
        "answer is withheld."
    )
    outcome: str = Field(
        description="`ok`, `proposed` (a write proposed for confirmation), `left_out` (above "
        "the external processing ceiling: not given to the model), `limit` (a limit of the "
        "turn was reached) or the code of the refusal."
    )
    view: AskShownRows | None = Field(
        default=None,
        description="`show_rows`: what was put on the asker's screen. Null while the answer is "
        "withheld.",
    )


class AskDisagreementSide(BaseModel):
    number: int = Field(description="The source, as `sources[].number`: its title and its date.")
    quote: str | None = Field(description="What the source says about it, word for word.")
    author: AuthorOut | None
    holds_when: str | None = Field(
        default=None, description="Decided that both hold: when this one does."
    )


class AskDisagreement(BaseModel):
    """Two sources of the answer that say different things. Only who reads both is told."""

    sides: list[AskDisagreementSide] = Field(
        description="Two, the older source first when it is known which one is."
    )
    contradiction_id: uuid.UUID | None = Field(
        description="Where it is decided (`/memory/contradictions/{id}`). Null when it is not "
        "kept: a source is not in the memory, or it changed since."
    )
    decided: bool = Field(description="Someone decided, and neither source changed since.")
    resolution: Resolution | None = None
    winner: int | None = Field(default=None, description="The number of the source chosen.")
    effective_on: date | None = Field(default=None, description="From when the chosen one applies.")
    can_decide: bool = Field(description="The caller can decide it, or undo the decision.")


class AskPersonReason(BaseModel):
    """What someone did with a source the asker reads."""

    did: who.Did
    item_id: uuid.UUID
    title: str | None
    page_id: uuid.UUID | None = Field(description="Set for a page: what to open.")
    whiteboard_id: uuid.UUID | None = None
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int


class AskPerson(BaseModel):
    """Someone who may know about what was asked."""

    user_id: uuid.UUID
    name: str
    avatar_url: str | None
    ask_about: str | None = Field(
        description="What they asked to be asked about, in their words, when it matches."
    )
    reasons: list[AskPersonReason] = Field(description="At most three, the strongest first.")

    @classmethod
    def of(cls, person: who.Person) -> Self:
        return cls.model_validate(person, from_attributes=True)


class AskTurnOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    conversation_title: str | None = None
    question: str
    mode: TurnMode
    outcome: Outcome = Field(
        description="`answered`, `not_covered` (the knowledge the asker can read does not "
        "answer it), `sources_only`, `no_model` (no chat model: the best passages instead), "
        "`provider_error` (see `retryable`), `people` (who to ask: see `people`)."
    )
    answer: str | None = Field(
        description="Plain text with citations like [1] that refer to `sources[].number`. "
        "Render it as text: it never contains links. Null when withheld or not applicable."
    )
    withheld: bool = Field(
        description="The answer relied on sources the asker can no longer access."
    )
    sources: list[AskSourceOut]
    sources_unavailable: bool = Field(
        default=False, description="Some sources the turn used are no longer available."
    )
    disagreements: list[AskDisagreement] = Field(
        default_factory=list,
        description="The sources of the answer that say different things, two by two.",
    )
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
    model_workspace_id: uuid.UUID | None = None
    model_level_rank: int | None = None
    feedback: Literal["up", "down"] | None
    created_at: datetime
    query: str | None = Field(
        default=None,
        description="What was searched, or the original question when the caller can no longer "
        "read what the rewrite depended on. Null for turns saved before the query was kept.",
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
    steps: list[AskStepOut] = Field(
        default_factory=list, description="Agent mode: the tools the assistant called, in order."
    )
    proposals: list["AskProposalOut"] = Field(
        default_factory=list,
        description="The writes proposed in this turn, by the assistant or from the answer's "
        "actions, each checked again like the conversation's proposals.",
    )
    people: list[AskPerson] | None = Field(
        default=None,
        description="`people`: up to three people to ask, found in what the asker reads; empty "
        "when there is nobody. Only in the response that answered it: names are never saved.",
    )
    notice: Notice | None = Field(
        default=None,
        description="Only in the response that answered it: `agent_unavailable`, the chat "
        "model refused tools, so the question was answered in answer mode; `agent_disabled`, "
        "agent mode is switched off on this instance (`ask_agent_mode`).",
    )


class AskStartEvent(BaseModel):
    """`start` event of the stream."""

    query: str = Field(description="What was searched (a follow-up is made standalone).")
    conversation_id: uuid.UUID = Field(description="The conversation the turn will be saved in.")
    turn_id: uuid.UUID = Field(description="The turn's ID, also used if the answer is stopped.")
    sources: list[AskSourceOut] = Field(description="The numbered sources given to the model.")
    mode: TurnMode = Field(
        default="answer",
        description="How it is answered. A second `start` in answer mode follows an `agent` one "
        "when the model refused tools.",
    )


class AskToolEvent(BaseModel):
    """`tool` event of agent mode: a tool starts or ends. Never what it read."""

    name: str
    phase: Literal["start", "end"]
    label: str = Field(description="What the tool does, in a few words (English).")
    outcome: str | None = Field(default=None, description="`end` only: as `AskStepOut.outcome`.")


class AskSourceEvent(BaseModel):
    """`source` event of agent mode: content newly given to the model, with the number
    the answer cites it by."""

    sources: list[AskSourceOut]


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


class AskConversationListItem(AskConversationOut):
    has_pending_proposal: bool


class AskVerifiedAnswer(BaseModel):
    found: bool


class AskConversationPage(BaseModel):
    items: list[AskConversationListItem]
    total: int


class AskFeedbackIn(BaseModel):
    vote: Literal["up", "down"] | None = Field(description="Null clears the vote.")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class AskPreferences(BaseModel):
    log_questions: bool = Field(
        description="Questions Ask Syna could not answer, and answers voted down, feed the "
        "knowledge health of the workspace, anonymously. Off: never."
    )


class WhoKnowsChoice(BaseModel):
    """What the caller chose about being suggested to colleagues of a workspace."""

    suggested: bool = Field(
        default=True, description="Whether Ask may suggest the caller as someone who knows."
    )
    ask_about: Annotated[
        str,
        BeforeValidator(lambda text: " ".join(text.split()) if isinstance(text, str) else text),
        StringConstraints(max_length=who.MAX_ASK_ABOUT),
    ] = Field(
        default="",
        description="What to ask the caller about, in their words: colleagues can read it.",
    )


class AskIntro(BaseModel):
    show_intro: bool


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
    question: str


class AskSuggestions(BaseModel):
    """Generic starter questions for a project."""

    items: list[AskSuggestionOut]


# --- Proposals (agent mode) --------------------------------------------------------------

ProposalStatus = Literal[
    "pending", "applying", "applied", "discarded", "expired", "stale", "failed"
]
ProposalField = Literal["project", "level", "title"]


class AskProposalNamed(BaseModel):
    id: uuid.UUID
    name: str | None


class AskProposalLinked(AskProposalNamed):
    value: str = Field(description="Where it is given: `<property>:<value>`, as in `names`.")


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
    """What goes to the trash with the target: the rows of a database. A page goes with
    everything under it, which is not counted."""

    rows: list[AskProposalNamed] = Field(default_factory=list)


class AskProposalThread(BaseModel):
    """The thread a message replies in: its first message, by whom and when."""

    id: uuid.UUID
    author: str | None
    created_at: datetime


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
    evidence: list[AskProposalNamed] = Field(
        default_factory=list, description="`add_fact`: the memory items it rests on."
    )
    thread: AskProposalThread | None = Field(
        default=None, description="`post_message`: the thread it replies in."
    )
    rows: list[AskProposalNamed] = Field(
        default_factory=list, description="`update_rows`: the rows it changes."
    )
    names: dict[str, str] = Field(
        default_factory=dict,
        description="Changes of rows: the names of what `arguments` gives by id. A property is "
        "named by its id, and an option or a person by `<property>:<value>`, both as given.",
    )
    linked: list[AskProposalLinked] = Field(
        default_factory=list, description="Changes of rows: the rows and pages it links."
    )
    stops_sharing: bool = Field(
        default=False,
        description="Changes of what is read outside its project now, through a public link, "
        "a site or as given to single people: it stops, since the text comes from other "
        "content.",
    )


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
    can_undo: bool = Field(
        default=False, description="`applied`: `/undo` can put back what the change replaced."
    )
    undone: bool = Field(default=False, description="`applied`, then undone by the asker.")
    expires_at: datetime
    decided_at: datetime | None
    created_at: datetime


AnswerAction = Literal["save_page", "create_task", "add_fact"]


class AskAnswerAction(BaseModel):
    """Turn a saved answer into a proposal, in one step and without a model."""

    action: AnswerAction = Field(
        description="`save_page`: a page with the answer and its sources (`project_id` "
        "required, `parent_id` optional). `create_task`: a row of the database `database_id` "
        "(it needs a title property), titled `title` or the question, with the answer as its "
        "body. `add_fact`: a fact with the answer's text and its memory items as evidence "
        "(`project_id` required without such sources)."
    )
    project_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    database_id: uuid.UUID | None = None
    level_rank: int | None = Field(
        default=None, ge=0, description="Raised to the highest level of the answer's sources."
    )
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
        | None
    ) = None


AskTurnOut.model_rebuild()
