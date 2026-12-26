"""The shapes of a rule (trigger, conditions, action) and the API models.

The same models validate what the API receives and what the database holds, so a
stored rule always reads back as one of these shapes.
"""

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

from syna.memory.schemas import MemoryItemOut

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]

Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS: tuple[str, ...] = get_args(Weekday)
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Triggers ---------------------------------------------------------------


class RuleMemoryTrigger(_Shape):
    """A memory item was created or its content changed (debounced)."""

    type: Literal["memory_item"] = "memory_item"
    events: list[Literal["created", "updated"]] = Field(
        default_factory=lambda: ["created", "updated"], min_length=1
    )
    debounce_seconds: int = Field(default=30, ge=0, le=3600)


class RulePageTrigger(_Shape):
    """A page changed (debounced: edits are continuous). Changes made by rules do not count."""

    type: Literal["page"] = "page"
    page_id: uuid.UUID | None = Field(default=None, description="Only this page; null: any page.")
    debounce_seconds: int = Field(default=120, ge=10, le=86400)


class RuleScheduleTrigger(_Shape):
    """Daily or weekly at a time of the workspace's time zone, or every few minutes."""

    type: Literal["schedule"] = "schedule"
    every: Literal["daily", "weekly", "interval"]
    time: str | None = Field(default=None, description="`HH:MM`, for daily and weekly.")
    weekday: Weekday | None = None
    interval_minutes: int | None = Field(default=None, ge=15, le=10080)

    @model_validator(mode="after")
    def _complete(self) -> "RuleScheduleTrigger":
        if self.every == "interval":
            if self.interval_minutes is None:
                raise ValueError("An interval schedule needs interval_minutes")
            return self
        if self.time is None or not _TIME.match(self.time):
            raise ValueError("A daily or weekly schedule needs a time as HH:MM")
        if self.every == "weekly" and self.weekday is None:
            raise ValueError("A weekly schedule needs a weekday")
        return self


class RulePropertyTrigger(_Shape):
    type: Literal["property_changed"] = "property_changed"
    property: str
    from_value: Any = None
    to: Any = None
    match_empty_from: bool = False
    match_empty_to: bool = False


class RuleRowCreatedTrigger(_Shape):
    type: Literal["row_created"] = "row_created"


class RuleDateReachedTrigger(_Shape):
    type: Literal["date_reached"] = "date_reached"
    property: str
    offset_days: int = Field(default=0, ge=-365, le=365)
    overdue: bool = False


class RuleButtonTrigger(_Shape):
    type: Literal["button_clicked"] = "button_clicked"
    property: str


ROW_EVENT_TYPES = frozenset({"property_changed", "row_created", "button_clicked"})


class RuleManualTrigger(_Shape):
    """Only when someone asks: run now."""

    type: Literal["manual"] = "manual"


RuleTrigger = Annotated[
    RuleMemoryTrigger
    | RulePageTrigger
    | RuleScheduleTrigger
    | RuleManualTrigger
    | RulePropertyTrigger
    | RuleRowCreatedTrigger
    | RuleDateReachedTrigger
    | RuleButtonTrigger,
    Field(discriminator="type"),
]


# --- Conditions -------------------------------------------------------------


class RuleConditions(_Shape):
    """Typed filters on the item a rule acts on; empty lists match everything."""

    project_ids: list[uuid.UUID] = Field(default_factory=list)
    kinds: list[Literal["source", "fact", "page"]] = Field(default_factory=list)
    source_types: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        default_factory=list
    )
    exclude_source_types: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        default_factory=list
    )
    connection_ids: list[uuid.UUID] = Field(default_factory=list)
    min_level_rank: int | None = Field(default=None, ge=0)
    max_level_rank: int | None = Field(default=None, ge=0)
    labels: list[Label] = Field(default_factory=list, description="Any of these labels.")
    text_contains: str | None = Field(
        default=None, max_length=200, description="In the title or the text, ignoring case."
    )


# --- Actions ----------------------------------------------------------------


class RuleSummariseAction(_Shape):
    """Write a short summary on items longer than ``min_chars``."""

    type: Literal["summarise"] = "summarise"
    min_chars: int = Field(default=1500, ge=0, le=1_000_000)
    max_words: int = Field(default=60, ge=10, le=300)


class RuleExtractFactsAction(_Shape):
    """Propose atomic facts with the item as evidence; the project's review setting applies."""

    type: Literal["extract_facts"] = "extract_facts"
    min_chars: int = Field(default=200, ge=0, le=1_000_000)
    max_facts: int = Field(default=8, ge=1, le=30)


class RuleClassifyAction(_Shape):
    """Assign labels from a closed set; the model may answer that none applies."""

    type: Literal["classify"] = "classify"
    labels: list[Label] = Field(min_length=1, max_length=30)
    multiple: bool = Field(default=False, description="Allow more than one label per item.")

    @model_validator(mode="after")
    def _distinct(self) -> "RuleClassifyAction":
        if len({label.casefold() for label in self.labels}) != len(self.labels):
            raise ValueError("Labels must be distinct")
        if any(label.casefold() == "none" for label in self.labels):
            raise ValueError("'none' is the answer when no label applies, not a label")
        return self


class RowFilter(_Shape):
    property: str
    operator: Literal["equals", "is_any_of"]
    value: str | list[str]


class RuleRowScope(_Shape):
    database_id: uuid.UUID
    filters: list[RowFilter] = Field(default_factory=list)


class RuleApproval(_Shape):
    """What the rule prepares waits for this person to approve it, at most ``valid_hours``."""

    approver_id: uuid.UUID
    valid_hours: int = Field(default=48, ge=1, le=720)


class RuleDigestAction(_Shape):
    """Write what changed in the scope since the last run, with citations, into a page
    (``target`` ``page``) or post it in a channel (``target`` ``channel``).

    With ``per_project`` a workspace-wide rule keeps one page per project. In a
    channel the digest is a message of the rule (``author_kind`` ``integration``)
    built only from what every reader of the channel can read; nothing is posted
    when nothing changed.

    With ``approval`` a run prepares the digest as a draft (``publications``): it is
    written or posted only when the approver approves it before it expires.
    """

    type: Literal["digest"] = "digest"
    rows: RuleRowScope | None = None
    target: Literal["page", "channel"] = "page"
    page_id: uuid.UUID | None = Field(
        default=None, description="Null: the rule creates its page on the first run."
    )
    conversation_id: uuid.UUID | None = Field(
        default=None, description="The channel of a `channel` digest."
    )
    per_project: bool = False
    title: Name = "Weekly digest"
    max_items: int = Field(default=40, ge=1, le=200)
    approval: RuleApproval | None = Field(
        default=None, description="Published only once this person approves it in time."
    )

    @model_validator(mode="after")
    def _target(self) -> "RuleDigestAction":
        if self.approval is not None and (
            self.per_project or (self.target == "page" and self.page_id is None)
        ):
            raise ValueError(
                "A digest waiting for approval goes to a page that exists or a channel"
            )
        if self.target == "channel":
            if self.conversation_id is None:
                raise ValueError("A digest posted in a channel needs conversation_id")
            if self.page_id is not None or self.per_project:
                raise ValueError("A digest posted in a channel has no page and no per_project")
        elif self.conversation_id is not None:
            raise ValueError("conversation_id is for a digest posted in a channel")
        return self


class RuleNotifyAction(_Shape):
    """When the rule matches, emit a notification for these people (those who can read the
    item) and, with ``conversation_id``, post a reference to the item in that channel.

    The message is the rule's (``author_kind`` ``integration``) and carries the item's
    id only; it is posted only when every reader of the channel can read the item.
    """

    type: Literal["notify"] = "notify"
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Also post in this channel."
    )

    @model_validator(mode="after")
    def _someone(self) -> "RuleNotifyAction":
        if not self.user_ids and self.conversation_id is None:
            raise ValueError("A notification needs recipients or a channel")
        return self


# Fields of an item a connection action may interpolate, and the ones a model wrote.
TEMPLATE_FIELDS = frozenset(
    {
        "item.id",
        "item.title",
        "item.url",
        "item.source_type",
        "item.item_type",
        "item.author_name",
        "item.occurred_at",
        "item.project_id",
    }
)
MODEL_TEMPLATE_FIELDS = frozenset({"item.summary", "item.labels"})
PLACEHOLDER = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")


class RuleConnectionAction(_Shape):
    """Call a write-back action of a connection with inputs templated from the item.

    Inputs are strings with ``{{item.title}}``-style placeholders, limited to
    whitelisted fields. Text written by a model (``item.summary``, ``item.labels``)
    is interpolated only into the inputs listed in ``model_text_inputs``.
    """

    type: Literal["connection_action"] = "connection_action"
    connection_id: uuid.UUID
    action: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    inputs: dict[Annotated[str, StringConstraints(max_length=64)], str] = Field(max_length=20)
    model_text_inputs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _whitelisted(self) -> "RuleConnectionAction":
        for name, template in self.inputs.items():
            if len(template) > 4000:
                raise ValueError(f"The input '{name}' is too long")
            for field in PLACEHOLDER.findall(template):
                if field in MODEL_TEMPLATE_FIELDS:
                    if name not in self.model_text_inputs:
                        raise ValueError(
                            f"'{field}' is written by a model: list '{name}' in "
                            "model_text_inputs to allow it"
                        )
                elif field not in TEMPLATE_FIELDS:
                    raise ValueError(f"'{field}' cannot be used in a connection action")
        unknown = set(self.model_text_inputs) - set(self.inputs)
        if unknown:
            raise ValueError(f"model_text_inputs names unknown inputs: {sorted(unknown)}")
        return self


# What a webhook may carry besides the ids, chosen in the rule: the rule's name, the kind
# and level of the item, and fields of the item.
WebhookField = Literal[
    "rule_name",
    "kind",
    "level_rank",
    "title",
    "url",
    "source_type",
    "item_type",
    "author_name",
    "occurred_at",
    "labels",
    "summary",
    "body",
]
WEBHOOK_FIELDS: tuple[str, ...] = get_args(WebhookField)


class RuleWebhookAction(_Shape):
    """Send a signed request to a webhook of the workspace (``/automation-webhooks``) with
    the ids of the item and the rule, and only the fields chosen here.

    Nothing is sent of an item above the webhook's level, outside its project or of a
    private audience. Only admins create and change these rules.
    """

    type: Literal["webhook"] = "webhook"
    webhook_id: uuid.UUID
    fields: list[WebhookField] = Field(default_factory=list, max_length=len(WEBHOOK_FIELDS))

    @model_validator(mode="after")
    def _distinct_fields(self) -> "RuleWebhookAction":
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("Fields must be distinct")
        return self


# How a living block lays out its answer (``syna.automations.shapes``).
BlockShape = Literal["auto", "list", "headings", "callouts", "table", "todos", "columns", "numbers"]
_BLOCK_SHAPE = (
    "How the answer is laid out. `auto`: each refresh picks the shape that serves the "
    "instruction. The others fix one; an answer that does not fill it is shown as a list."
)


class RuleLivingBlockAction(_Shape):
    """Keep a block of a page answering an instruction, grounded with citations."""

    type: Literal["living_block"] = "living_block"
    page_id: uuid.UUID
    instruction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3)] = Field(
        max_length=500
    )
    project_ids: list[uuid.UUID] = Field(
        default_factory=list, description="Where to look; empty: every project the page allows."
    )
    max_statements: int = Field(default=8, ge=1, le=30)
    shape: BlockShape = Field(default="auto", description=_BLOCK_SHAPE)


class RowValue(_Shape):
    property: str
    source: Literal["value", "today", "actor", "creator", "property", "formula"] = "value"
    value: Any = None


class RowSetStep(_Shape):
    type: Literal["set_properties"]
    values: list[RowValue] = Field(min_length=1, max_length=20)


class RowCreateStep(_Shape):
    type: Literal["create_row"]
    target_database_id: uuid.UUID
    relation_property: str
    values: list[RowValue] = Field(default_factory=list, max_length=20)


class RowDuplicateStep(_Shape):
    type: Literal["duplicate_row"]


class RowNotifyStep(RuleNotifyAction):
    recipient_property: str | None = None

    @model_validator(mode="after")
    def _someone(self) -> "RowNotifyStep":
        if not (self.recipient_property or self.user_ids or self.conversation_id):
            raise ValueError("A notification needs recipients or a channel")
        return self


class RowModelStep(_Shape):
    type: Literal["fill_property"]
    property: str
    instruction: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class RowConnectionStep(RuleConnectionAction):
    property_inputs: dict[str, str] = Field(default_factory=dict, max_length=20)


class RowWebhookStep(RuleWebhookAction):
    """A webhook step of a row rule: also the values of these properties of the row.

    ``body`` is the row page's own text, without its values; a ``summary`` is not
    offered, as it is written from every value of the row."""

    properties: list[Annotated[str, StringConstraints(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=30
    )

    @model_validator(mode="after")
    def _distinct_properties(self) -> "RowWebhookStep":
        if len(set(self.properties)) != len(self.properties):
            raise ValueError("Properties must be distinct")
        if "summary" in self.fields:
            raise ValueError("A row step sends chosen values, not a summary of every value")
        return self


RowStep = Annotated[
    RowSetStep
    | RowCreateStep
    | RowDuplicateStep
    | RowNotifyStep
    | RowModelStep
    | RowConnectionStep
    | RowWebhookStep,
    Field(discriminator="type"),
]


class RuleDatabaseAction(RuleRowScope):
    type: Literal["database_action"] = "database_action"
    operation: Literal[
        "notify", "create_tasks_from_actions", "create_onboarding_project", "steps", "create_row"
    ]
    recipient_property: str | None = None
    date_property: str | None = None
    offset_days: int = 0
    filter: dict[str, Any] | None = None
    template_id: uuid.UUID | None = Field(
        default=None, description="For `create_row`: the template the new row starts from."
    )
    title: str | None = Field(
        default=None, max_length=255, description="For `create_row`: instead of the template's."
    )
    values: dict[str, Any] = Field(
        default_factory=dict,
        max_length=50,
        description="For `create_row`: the values of the new row by property id, on top of the "
        "template's.",
    )
    steps: list[RowStep] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _steps(self) -> "RuleDatabaseAction":
        if (self.operation == "steps") != bool(self.steps):
            raise ValueError("Choose at least one row action")
        if self.operation == "steps" and (
            self.filters or self.date_property or self.recipient_property
        ):
            raise ValueError("Use the view filter and row steps for this rule")
        if self.operation != "create_row" and (self.template_id or self.title or self.values):
            raise ValueError("A template, a title and values are for the rules that create a row")
        return self


RuleAction = Annotated[
    RuleSummariseAction
    | RuleExtractFactsAction
    | RuleClassifyAction
    | RuleDigestAction
    | RuleNotifyAction
    | RuleConnectionAction
    | RuleLivingBlockAction
    | RuleDatabaseAction
    | RuleWebhookAction,
    Field(discriminator="type"),
]

# Actions that act on one memory item at a time; the others write a page region.
ITEM_ACTIONS = frozenset(
    {"summarise", "extract_facts", "classify", "notify", "connection_action", "webhook"}
)
# Actions that react to an event only, never to a schedule or a manual run.
EVENT_ACTIONS = frozenset({"notify", "connection_action", "webhook"})
PAGE_ACTIONS = frozenset({"digest", "living_block"})
# Actions that call a model; a digest uses one when there is one.
MODEL_ACTIONS = frozenset({"summarise", "extract_facts", "classify", "living_block"})


class RuleDefinition(_Shape):
    """What a rule does; checked as a whole."""

    trigger: RuleTrigger
    conditions: RuleConditions = Field(default_factory=RuleConditions)
    action: RuleAction

    @model_validator(mode="after")
    def _consistent(self) -> "RuleDefinition":
        if self.action.type in EVENT_ACTIONS and self.trigger.type not in ("memory_item", "page"):
            raise ValueError(
                "Notifications, connection actions and webhooks react to a memory or page event"
            )
        if (
            self.trigger.type in {*ROW_EVENT_TYPES, "date_reached"}
            and self.action.type != "database_action"
        ):
            raise ValueError("A row trigger requires a database action")
        if self.action.type == "database_action" and self.trigger.type not in (
            *ROW_EVENT_TYPES,
            "date_reached",
            "schedule",
        ):
            raise ValueError("A database action requires a row trigger or a schedule")
        if (
            self.action.type == "database_action"
            and self.action.operation == "steps"
            and self.trigger.type == "schedule"
        ):
            raise ValueError("A row rule requires a row trigger")
        if (
            self.action.type == "database_action"
            and self.action.operation == "create_row"
            and (self.trigger.type != "schedule" or self.trigger.every == "interval")
        ):
            raise ValueError("A recurring row is created every day or every week")
        low, high = self.conditions.min_level_rank, self.conditions.max_level_rank
        if low is not None and high is not None and low > high:
            raise ValueError("min_level_rank is above max_level_rank")
        return self


# --- API --------------------------------------------------------------------

# A response always carries every field of a rule: its own models, so that the schema tells
# clients which variants a request takes and which a response returns.


class _Complete(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


class RuleMemoryTriggerOut(RuleMemoryTrigger, _Complete):
    pass


class RulePageTriggerOut(RulePageTrigger, _Complete):
    pass


class RuleScheduleTriggerOut(RuleScheduleTrigger, _Complete):
    pass


class RuleManualTriggerOut(RuleManualTrigger, _Complete):
    pass


class RuleConditionsOut(RuleConditions, _Complete):
    pass


class RuleSummariseActionOut(RuleSummariseAction, _Complete):
    pass


class RuleExtractFactsActionOut(RuleExtractFactsAction, _Complete):
    pass


class RuleClassifyActionOut(RuleClassifyAction, _Complete):
    pass


class RuleDigestActionOut(RuleDigestAction, _Complete):
    pass


class RuleNotifyActionOut(RuleNotifyAction, _Complete):
    pass


class RuleConnectionActionOut(RuleConnectionAction, _Complete):
    pass


class RuleLivingBlockActionOut(RuleLivingBlockAction, _Complete):
    pass


class RulePropertyTriggerOut(RulePropertyTrigger, _Complete):
    pass


class RuleRowCreatedTriggerOut(RuleRowCreatedTrigger, _Complete):
    pass


class RuleDateReachedTriggerOut(RuleDateReachedTrigger, _Complete):
    pass


class RuleButtonTriggerOut(RuleButtonTrigger, _Complete):
    pass


class RowValueOut(RowValue, _Complete):
    pass


class RowSetStepOut(RowSetStep, _Complete):
    values: list[RowValueOut]


class RowCreateStepOut(RowCreateStep, _Complete):
    values: list[RowValueOut] = Field(default_factory=list)


class RowNotifyStepOut(RowNotifyStep, _Complete):
    pass


class RowConnectionStepOut(RowConnectionStep, _Complete):
    pass


class RowWebhookStepOut(RowWebhookStep, _Complete):
    pass


class RuleWebhookActionOut(RuleWebhookAction, _Complete):
    pass


RowStepOut = Annotated[
    RowSetStepOut
    | RowCreateStepOut
    | RowDuplicateStep
    | RowNotifyStepOut
    | RowModelStep
    | RowConnectionStepOut
    | RowWebhookStepOut,
    Field(discriminator="type"),
]


class RuleDatabaseActionOut(RuleDatabaseAction, _Complete):
    steps: list[RowStepOut] = Field(default_factory=list)


RuleTriggerOut = Annotated[
    RuleMemoryTriggerOut
    | RulePageTriggerOut
    | RuleScheduleTriggerOut
    | RuleManualTriggerOut
    | RulePropertyTriggerOut
    | RuleRowCreatedTriggerOut
    | RuleDateReachedTriggerOut
    | RuleButtonTriggerOut,
    Field(discriminator="type"),
]
RuleActionOut = Annotated[
    RuleSummariseActionOut
    | RuleExtractFactsActionOut
    | RuleClassifyActionOut
    | RuleDigestActionOut
    | RuleNotifyActionOut
    | RuleConnectionActionOut
    | RuleLivingBlockActionOut
    | RuleDatabaseActionOut
    | RuleWebhookActionOut,
    Field(discriminator="type"),
]

RuleState = Literal["active", "disabled", "paused", "waiting_for_model"]


class AutomationRuleCreate(BaseModel):
    name: Name
    project_id: uuid.UUID | None = Field(
        default=None, description="Null: a workspace-wide rule (admins only)."
    )
    enabled: bool = True
    trigger: RuleTrigger
    conditions: RuleConditions = Field(default_factory=RuleConditions)
    action: RuleAction


class LivingBlockChanges(_Shape):
    """What to change in the action of a living block; the rest stays as it is stored now,
    also what someone else changed meanwhile."""

    instruction: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=3), Field(max_length=500)
        ]
        | None
    ) = None
    project_ids: list[uuid.UUID] | None = None
    max_statements: int | None = Field(default=None, ge=1, le=30)
    shape: BlockShape | None = Field(default=None, description=_BLOCK_SHAPE)

    @model_validator(mode="after")
    def _no_empty_change(self) -> "LivingBlockChanges":
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Leave out what does not change: null is not a value here")
        return self


class AutomationRuleUpdate(BaseModel):
    """Fields to change; the others keep their value."""

    name: Name | None = None
    enabled: bool | None = None
    trigger: RuleTrigger | None = None
    conditions: RuleConditions | None = None
    action: RuleAction | None = None
    living_block: LivingBlockChanges | None = Field(
        default=None,
        description="For the rule of a living block, in place of `action`: only what changes.",
    )

    @model_validator(mode="after")
    def _one_action(self) -> "AutomationRuleUpdate":
        if self.action is not None and self.living_block is not None:
            raise ValueError("Give a whole action or the changes of a living block, not both")
        return self


class AutomationAgentLimits(BaseModel):
    """The limits of the access token of the agent that created or last changed the rule:
    every run reads and writes only within them."""

    token_name: str = Field(description="The name of the token, as it was when it wrote.")
    project_ids: list[uuid.UUID] | None = Field(
        description="The only projects the rule reaches; null: every project of the owner."
    )
    max_level_rank: int | None = Field(
        description="The most confidential level the rule reaches; null: the owner's."
    )
    include_conversations: bool = Field(
        description="Whether the rule reaches content restricted to a conversation's people."
    )


class AutomationWaiting(BaseModel):
    """Items the rule has not worked on: they came with a large import, or when the model calls
    of the day were spent. Only those the caller can read are counted."""

    held: int = Field(description="Waiting for someone to ask: the rule does not start on them.")
    asked: int = Field(description="Asked for: the rule works on them a few at a time.")
    per_day: int = Field(
        description="Model calls a day all the rules of the workspace may spend on what was "
        "asked: an item takes about one."
    )


class AutomationWaitingAsk(BaseModel):
    latest: int = Field(
        ge=0,
        description="The rule works on this many of the waiting items, the latest first: never "
        "on more than the person was told. 0: on none, they go back to waiting.",
    )


class AutomationRuleOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    enabled: bool
    trigger: RuleTriggerOut
    conditions: RuleConditionsOut
    action: RuleActionOut
    owner_id: uuid.UUID | None
    default_key: str | None = Field(description="Set for a rule shipped by default.")
    is_default: bool
    edited: bool = Field(description="A default rule that differs from its default.")
    state: RuleState = Field(
        description="`waiting_for_model`: the rule needs a model and none is configured."
    )
    paused_at: datetime | None
    pause_code: str | None = Field(
        description=(
            "`owner_lost_access`, `two_step_required` (the workspace requires two-step "
            "verification and the owner has not turned it on), `repeated_failures`, "
            "`block_removed`, `invite_withdrawn` (it names a person whose invitation was "
            "withdrawn) or `agent_token_revoked` (the token of `agent_limits` was "
            "revoked together with the rules written with it)."
        )
    )
    pause_reason: str | None
    next_run_at: datetime | None
    created_at: datetime
    updated_at: datetime
    can_edit: bool = Field(description="Whether the caller may change this rule.")
    waiting: AutomationWaiting | None = Field(
        default=None, description="Null when no item waits for this rule."
    )
    agent_limits: AutomationAgentLimits | None = Field(
        default=None,
        description=(
            "Set for a rule an agent created or last changed through the agent server: it "
            "runs within the limits of the agent's token until its owner removes them."
        ),
    )


class AutomationRunOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    trigger: str
    status: Literal["running", "succeeded", "skipped", "failed"]
    target_type: str | None
    target_id: uuid.UUID | None
    read_count: int
    written_count: int
    skipped: dict[str, int] = Field(
        description=(
            "Reason to count: confidentiality (above the external processing ceiling, or not "
            "readable by every reader of the target channel), "
            "no_access, conditions, unchanged, duplicate, rejected_output, too_short, "
            "budget, waiting_for_model, page_unavailable, channel_unavailable, "
            "connection_paused, webhook_paused, written_by_agent (a scheduled run sends "
            "nothing out of what an agent of the workspace wrote last)."
        )
    )
    model_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal | None
    attempts: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None

    @computed_field
    @property
    def unchanged(self) -> bool:
        """The run produced what was there already, so it wrote nothing."""
        return self.written_count == 0 and self.skipped.get("unchanged", 0) > 0


class AutomationRunPage(BaseModel):
    items: list[AutomationRunOut]
    next_cursor: str | None = Field(
        description="Pass it as `cursor` to get the next, older page. Null on the last page."
    )


class AutomationRunQueued(BaseModel):
    rule_id: uuid.UUID
    queued: bool = Field(description="False when a run of this rule is already waiting.")


class AutomationDryRunRequest(BaseModel):
    item_id: uuid.UUID | None = Field(
        default=None, description="The item to try an item rule on; page rules ignore it."
    )


class AutomationRuleDraft(BaseModel):
    """A rule that is not saved: what creating it would take."""

    project_id: uuid.UUID | None = Field(
        default=None, description="Null: a workspace-wide rule (admins only)."
    )
    trigger: RuleTrigger
    conditions: RuleConditions = Field(default_factory=RuleConditions)
    action: RuleAction


class AutomationRuleDryRunRequest(AutomationRuleDraft):
    item_id: uuid.UUID | None = Field(
        default=None, description="The item to try an item rule on; page rules ignore it."
    )


class AutomationDryRunFact(BaseModel):
    statement: str
    evidence_ids: list[uuid.UUID]


class AutomationDryRunStatement(BaseModel):
    text: str
    source_ids: list[uuid.UUID]


class AutomationRowWebhookPreview(BaseModel):
    """The body a webhook step would send for a row, without its delivery id."""

    step: int = Field(description="The position of the step in the rule, from 0.")
    payload: dict[str, Any]


class AutomationRowPreview(BaseModel):
    row_id: uuid.UUID
    title: str
    values: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)
    webhooks: list[AutomationRowWebhookPreview] = Field(default_factory=list)


class AutomationDryRun(BaseModel):
    """What the rule would do, without saving anything."""

    action: str
    status: Literal["would_write", "nothing_to_do", "skipped"]
    skipped: dict[str, int]
    unchanged: bool = Field(
        default=False,
        description="What the rule would write is what is there already: nothing would change.",
    )
    summary: str | None = None
    facts: list[AutomationDryRunFact] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    recipient_ids: list[uuid.UUID] = Field(default_factory=list)
    connection_inputs: dict[str, Any] | None = None
    webhook_payload: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The body a webhook would receive, without its delivery id. For the steps of a row "
            "rule, each row shows its own (`rows[].webhooks`)."
        ),
    )
    statements: list[AutomationDryRunStatement] = Field(default_factory=list)
    model_calls: int = 0
    rows: list[AutomationRowPreview] = Field(default_factory=list)


class AutomationMatches(BaseModel):
    """The latest items a rule would act on, as the caller may read them."""

    items: list[MemoryItemOut]


class AutomationOverviewRule(BaseModel):
    id: uuid.UUID
    name: str
    project_id: uuid.UUID | None
    action: str
    trigger: str
    state: RuleState
    is_default: bool
    last_run_at: datetime | None = Field(
        description="Null too when the caller is not cleared for all the rule reads."
    )
    last_status: str | None
    failures_24h: int | None = Field(
        description="Null unless the caller is cleared for all the rule reads (its owner's level)."
    )
    runs_24h: int | None


class AutomationOverview(BaseModel):
    model_configured: bool
    model_calls_24h: int | None = Field(
        description="Null unless the caller is an admin cleared for every level of the workspace."
    )
    model_call_budget: int
    cost_usd_24h: Decimal | None
    rules: list[AutomationOverviewRule]


class AutomationLivingBlockCreate(BaseModel):
    instruction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3)] = Field(
        max_length=500, description="The question or instruction the block answers."
    )
    name: Name | None = Field(default=None, description="Defaults to the instruction.")
    project_ids: list[uuid.UUID] = Field(default_factory=list)
    shape: BlockShape = Field(default="auto", description=_BLOCK_SHAPE)
    trigger: RuleTrigger = Field(
        default_factory=lambda: RuleScheduleTrigger(every="daily", time="07:00"),
        description="A schedule, `memory_item` (when sources change) or `manual`.",
    )
    after_block_id: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = Field(
        default=None,
        description=(
            "The id of the block of the page after which the new block goes; it must be a "
            "block of the page outside living blocks. Without it, and without `at_start`, "
            "the block goes at the end."
        ),
    )
    at_start: bool = Field(default=False, description="Put the block first on the page.")

    @model_validator(mode="after")
    def _one_place(self) -> "AutomationLivingBlockCreate":
        if self.at_start and self.after_block_id is not None:
            raise ValueError("Give a block to place the new one after, or the start, not both")
        return self


class AutomationBlockSource(BaseModel):
    """A cited item as the reader may see it: no title when restricted or removed."""

    item_id: uuid.UUID
    state: Literal["available", "restricted", "removed"]
    title: str | None = None


class AutomationLivingBlockOut(BaseModel):
    rule_id: uuid.UUID
    page_id: uuid.UUID
    name: str
    instruction: str | None
    action: Literal["living_block", "digest"]
    shape: BlockShape | None = Field(
        description="The shape its rule asks for; null for a digest, which is always a list."
    )
    state: RuleState
    content_state: Literal["preparing", "pending", "ready", "empty", "failed"] = Field(
        description=(
            "What the block shows, for clients to translate its text: waiting for its first "
            "refresh, emptied and waiting for one, ready, nothing found, or its last refresh "
            "failed (what is shown is from before)."
        )
    )
    generated_at: datetime | None
    sources: list[AutomationBlockSource]


class RowAutomationChangeOut(BaseModel):
    id: uuid.UUID
    rule_name: str | None
    owner_id: uuid.UUID | None
    created_at: datetime
    property_ids: list[str]
    pending: dict[str, Any] = Field(default_factory=dict)
    state: Literal["applied", "pending", "undone", "dismissed"]
    can_change: bool
    created_row: bool


# --- Webhooks ---------------------------------------------------------------

WebhookName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
WebhookUrl = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]


class AutomationWebhookCreate(BaseModel):
    name: WebhookName
    url: WebhookUrl = Field(
        description=(
            "An https address on a public host, unless the operator allows the host in "
            "`SYNA_CONNECTOR_ALLOWED_HOSTS`."
        )
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Only content of this project; null: of any project."
    )
    level_rank: int = Field(
        ge=0, description="The most confidential level whose content it may carry."
    )


class AutomationWebhookUpdate(BaseModel):
    """Fields to change; the others keep their value. The project stays."""

    name: WebhookName | None = None
    url: WebhookUrl | None = None
    level_rank: int | None = Field(default=None, ge=0)


class AutomationWebhookOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    name: str
    url: str
    level_rank: int
    active: bool = Field(description="False while paused after repeated failures.")
    paused_at: datetime | None
    pause_reason: str | None
    failing_since: datetime | None
    failure_count: int
    rule_count: int = Field(description="How many rules send to it.")
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    secret: str | None = Field(
        default=None, description="The signing secret: only when created and when rotated."
    )


class AutomationWebhookDeliveryOut(BaseModel):
    """A request sent to a webhook: its status only, never its content."""

    id: uuid.UUID
    rule_id: uuid.UUID | None
    event_type: str
    status: Literal["pending", "delivered", "failed", "dropped"]
    attempts: int
    response_status: int | None
    error: str | None
    created_at: datetime
    last_attempt_at: datetime | None
    next_attempt_at: datetime | None
    delivered_at: datetime | None
