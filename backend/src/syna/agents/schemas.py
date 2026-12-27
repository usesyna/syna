"""What an agent may do and what starts it, and the API models."""

import calendar
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, available_timezones

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from syna.auth.schemas import Language
from syna.automations.schemas import WEEKDAYS, Weekday
from syna.messaging.integration_schemas import Avatar

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Instructions = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
]

Ability = Literal[
    "pages",
    "databases",
    "whiteboards",
    "conversations",
    "write_pages",
    "write_rows",
    "post_messages",
]
# Which of the models of the workspace an agent works with: the one that answers in Ask, or
# the one of the automatic jobs, usually smaller and cheaper.
AgentModel = Literal["chat", "fast"]
MODELS: tuple[AgentModel, ...] = ("chat", "fast")
Unavailable = Literal["switched_off", "no_model", "no_tools"]
Trigger = Literal["manual", "schedule", "event", "mention"]
RunStatus = Literal["queued", "running", "succeeded", "limited", "stopped", "failed"]
# Why an agent no longer starts by itself.
# ``stopped``: by who oversees it, who alone turns it on again when they are not the person
# behind it.
PauseReason = Literal["admin_lost", "access_lost", "failures", "stopped"]
# Why a run did not finish.
RunReason = Literal[
    "budget",
    "person_budget",
    "actions",
    "time",
    "rounds",
    "rate",
    "stopped",
    "switched_off",
    "access_changed",
    "no_access",
    "no_model",
    "model_error",
    "confidentiality",
    "interrupted",
    "nothing_to_do",
]

# What every agent reads with, then what each ability adds. No tool here deletes, or changes
# people, levels, settings, tokens or links: an agent has no other tool than these.
BASE_TOOLS = frozenset(
    {
        "list_projects",
        "search",
        "get_memory_item",
        "find_related",
        "recent_changes",
        "get_backlinks",
    }
)
TOOLS: dict[Ability, frozenset[str]] = {
    "pages": frozenset({"list_pages", "get_page"}),
    "databases": frozenset(
        {"list_databases", "get_database", "query_database", "get_row", "calculate_database"}
    ),
    "whiteboards": frozenset({"list_whiteboards", "get_whiteboard"}),
    "conversations": frozenset(
        {
            "list_conversations",
            "read_conversation",
            "read_thread",
            "get_message",
            "search_messages",
        }
    ),
    "write_pages": frozenset({"create_page", "update_page"}),
    "write_rows": frozenset({"create_rows", "update_row"}),
    "post_messages": frozenset({"post_message"}),
}
WRITE_TOOLS = TOOLS["write_pages"] | TOOLS["write_rows"] | TOOLS["post_messages"]
# An agent that writes something reads it too.
_NEEDS: dict[Ability, Ability] = {
    "write_pages": "pages",
    "write_rows": "databases",
    "post_messages": "conversations",
}

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_BUDGET = Decimal(10_000)
MAX_ACTIONS = 50


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentSchedule(_Shape):
    """When it starts by itself, at a time of `time_zone`."""

    every: Literal["daily", "weekly", "monthly"]
    time: str = Field(pattern=_TIME.pattern, description="`HH:MM`.")
    weekday: Weekday | None = Field(default=None, description="For a weekly schedule.")
    day: int | None = Field(
        default=None,
        ge=1,
        le=31,
        description="For a monthly schedule; the last day of the month when it is shorter.",
    )
    time_zone: str = Field(max_length=64)

    @model_validator(mode="after")
    def _complete(self) -> "AgentSchedule":
        if self.every == "weekly" and self.weekday is None:
            raise ValueError("A weekly schedule needs a weekday")
        if self.every == "monthly" and self.day is None:
            raise ValueError("A monthly schedule needs a day")
        if self.time_zone not in available_timezones():
            raise ValueError("Unknown time zone")
        return self

    def _fires_on(self, day: date) -> bool:
        if self.every == "daily":
            return True
        if self.every == "weekly":
            return WEEKDAYS[day.weekday()] == self.weekday
        assert self.day is not None
        return day.day == min(self.day, calendar.monthrange(day.year, day.month)[1])

    def next_after(self, after: datetime) -> datetime:
        """The first time strictly after ``after`` it fires, in UTC."""
        zone = ZoneInfo(self.time_zone)
        hour, minute = (int(part) for part in self.time.split(":"))
        day = after.astimezone(zone).date()
        for _ in range(64):
            if self._fires_on(day):
                at = datetime.combine(day, time(hour, minute), tzinfo=zone).astimezone(UTC)
                if at > after:
                    return at
            day += timedelta(days=1)
        raise AssertionError("A monthly schedule fires within two months")


class PageChanged(_Shape):
    type: Literal["page_changed"]
    page_id: uuid.UUID


class RowCreated(_Shape):
    type: Literal["row_created"]
    database_id: uuid.UUID


class RowChanged(_Shape):
    type: Literal["row_changed"]
    database_id: uuid.UUID
    property: str | None = Field(
        max_length=64, description="Only when this property changes; null: any."
    )


class ItemAdded(_Shape):
    """Something was added to the memory of a project: a note, an import, a meeting."""

    type: Literal["item_added"]
    project_id: uuid.UUID


AgentEvent = Annotated[
    PageChanged | RowCreated | RowChanged | ItemAdded, Field(discriminator="type")
]


class _Limits(_Shape):
    read_project_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    write_project_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=200,
        description="Where it writes by itself, among the projects it reads. Elsewhere its "
        "changes are proposed to the person behind it.",
    )
    max_level_rank: int = Field(ge=0, description="It reads and writes nothing above this level.")
    abilities: list[Ability] = Field(default_factory=lambda: ["pages", "databases"])
    schedule: AgentSchedule | None = None
    event: AgentEvent | None = None
    on_mention: bool = Field(
        default=False,
        description="People may start it by mentioning it in a channel it was added to or in a "
        "comment of a project it reads. It answers there.",
    )
    model: AgentModel | None = Field(
        default=None,
        description="The model it works with, among those of the workspace: `chat`, the one of "
        "Ask, or `fast`, the one of the automatic jobs. Omitted: it stays as it is, `chat` for "
        "a new agent.",
    )
    monthly_budget_usd: Decimal = Field(default=Decimal(5), gt=0, le=MAX_BUDGET, decimal_places=2)
    max_actions: int = Field(
        default=10,
        ge=0,
        le=MAX_ACTIONS,
        description="Changes and proposals it may make in one run.",
    )

    @model_validator(mode="after")
    def _consistent(self) -> "_Limits":
        self.read_project_ids = list(dict.fromkeys(self.read_project_ids))
        self.write_project_ids = list(dict.fromkeys(self.write_project_ids))
        self.abilities = list(dict.fromkeys(self.abilities))
        if not set(self.write_project_ids) <= set(self.read_project_ids):
            raise ValueError("An agent writes only in projects it reads")
        for ability in self.abilities:
            if (needed := _NEEDS.get(ability)) and needed not in self.abilities:
                raise ValueError(f"{ability} needs {needed}")
        return self


class AgentSave(_Limits):
    """The whole of an agent: who saves it becomes the person behind it."""

    name: Name
    description: str = Field(default="", max_length=500)
    avatar: Avatar = Field(default="", description="An emoji, or the `:name:` of a custom one.")
    instructions: Instructions


class AgentCreate(AgentSave):
    template: str | None = Field(default=None, max_length=32)
    language: Language | None = Field(
        default=None,
        description="Of what it says when it cannot answer; without it, the one of the caller.",
    )


class AgentEnabled(BaseModel):
    enabled: bool


class AgentBudget(BaseModel):
    monthly_budget_usd: Decimal = Field(gt=0, le=MAX_BUDGET, decimal_places=2)


class AgentNamed(BaseModel):
    id: uuid.UUID
    name: str


class AgentOut(BaseModel):
    """An agent as every member of the workspace sees it."""

    id: uuid.UUID
    bot_id: uuid.UUID
    user_id: uuid.UUID
    name: str
    description: str
    avatar: str
    enabled: bool
    pause_reason: PauseReason | None
    on_mention: bool
    last_run_at: datetime | None
    unavailable: Unavailable | None = Field(
        description="Why it cannot run now: agents are switched off, or the model it works with "
        "is not configured or takes no tools. For admins; the others do not see such an agent "
        "in the list."
    )


class AgentModelOut(BaseModel):
    """A model an agent may work with."""

    model: AgentModel
    name: str | None = Field(description="The name of the model; null when none is configured.")
    unavailable: Unavailable | None = Field(description="Why an agent cannot work with it.")
    input_usd: Decimal | None = Field(
        description="List price of a million tokens read, when it is known."
    )
    output_usd: Decimal | None = Field(
        description="List price of a million tokens written, when it is known."
    )


class AgentSetup(BaseModel):
    """What an agent was set up with: for who may change it."""

    instructions: str
    template: str | None
    sponsor: AgentNamed | None = Field(description="The person it works with the access of.")
    read_projects: list[AgentNamed]
    write_project_ids: list[uuid.UUID]
    hidden_projects: int = Field(
        description="Projects it was given that the caller does not reach: saving the agent "
        "takes them away from it."
    )
    max_level_rank: int
    abilities: list[Ability]
    schedule: AgentSchedule | None
    event: AgentEvent | None
    model: AgentModel
    models: list[AgentModelOut] = Field(description="What `model` may be, as it is now.")
    monthly_budget_usd: Decimal
    spent_this_month_usd: Decimal
    max_actions: int
    next_run_at: datetime | None


class AgentCosts(BaseModel):
    monthly_budget_usd: Decimal
    spent_this_month_usd: Decimal


class AgentDetail(AgentOut):
    can_manage: bool = Field(
        description="The caller may change it: an admin, or who may create agents, of theirs."
    )
    costs: AgentCosts | None = Field(
        default=None,
        description="For who looks after AI and costs too, who may also stop the agent and "
        "limit what it spends.",
    )
    setup: AgentSetup | None = None


class AgentTemplateOut(BaseModel):
    key: str
    name: str
    description: str
    avatar: str
    instructions: str
    abilities: list[Ability]
    schedule: AgentSchedule | None
    monthly_budget_usd: Decimal
    max_actions: int


class AgentList(BaseModel):
    agents: list[AgentOut]
    can_manage: bool
    yours: AgentCosts | None = Field(
        description="What the caller's agents may spend together this month and have spent: null "
        "for who may have none and for admins, whom nothing limits together."
    )
    unavailable: Unavailable | None = Field(
        description="Why no agent can run here: switched off on this server, no language "
        "model, or none that takes tools."
    )


class AgentTarget(BaseModel):
    """Something a run read or changed, as the caller may see it now."""

    kind: str
    id: uuid.UUID
    title: str | None
    # A page or row to open, or the conversation of a message.
    page_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


class AgentChangeOut(BaseModel):
    index: int
    tool: str
    proposed: bool = Field(
        description="Only proposed: it waits for the person behind the agent in Ask."
    )
    target: AgentTarget | None
    count: int = 1
    can_undo: bool
    undone_at: datetime | None = None


class AgentStepOut(BaseModel):
    tool: str
    label: str
    outcome: str


class AgentVerification(BaseModel):
    """What the second pass found. `done` is false when it could not run."""

    done: bool
    follows_instructions: bool | None = None
    unverified: list[str] = Field(
        default_factory=list, description="What it could not verify, in the agent's words."
    )


class AgentRunOut(BaseModel):
    """A run. `restricted` when the caller may not read all it read, or something it read is
    gone: only its times, its state and its cost are given then, and only to admins."""

    id: uuid.UUID
    agent_id: uuid.UUID
    status: RunStatus
    trigger: Trigger
    reason: RunReason | None
    restricted: bool
    restricted_because: Literal["no_access", "gone"] | None = Field(
        description="Why it is restricted: the caller cannot open something it read, or "
        "something it read no longer exists."
    )
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    actions: int
    cost_usd: Decimal | None = Field(description="Estimated; for admins only.")
    model: str | None = Field(description="The model it worked with, once it called it.")
    unverified: int = Field(description="How many statements could not be verified.")


class AgentRunDetail(AgentRunOut):
    asked_by: AgentNamed | None = None
    started_from: AgentTarget | None = None
    answer: str | None = None
    sources: list["AgentSource"] = Field(default_factory=list)
    read: list[AgentTarget] = Field(default_factory=list)
    read_total: int = 0
    steps: list[AgentStepOut] = Field(default_factory=list)
    changes: list[AgentChangeOut] = Field(default_factory=list)
    verification: AgentVerification | None = None
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="The conversation of Ask with its proposals, for the person behind the agent.",
    )


class AgentSource(AgentTarget):
    number: int


class AgentRunPage(BaseModel):
    runs: list[AgentRunOut]
    has_more: bool


type Json = dict[str, Any]
