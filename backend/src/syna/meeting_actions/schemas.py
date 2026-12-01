import uuid
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

MAX_APPROVALS = 50
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class ActionRow(BaseModel):
    """The row an action item became, when the caller can open it."""

    id: uuid.UUID
    database_id: uuid.UUID
    project_id: uuid.UUID
    title: str
    key: str | None = Field(description="The value of the unique id property, such as `SYN-12`.")


class ActionProposal(BaseModel):
    id: str = Field(description="Names the action item inside its meeting.")
    text: str
    owner_name: str | None = Field(description="Who the meeting gave it to, as it was written.")
    user_id: uuid.UUID | None = Field(
        description="The only workspace member with that name; null when none or several match."
    )
    owner_ambiguous: bool = Field(description="Whether several members have that name.")
    done: bool
    row: ActionRow | None = None
    created: bool = Field(
        description="Whether a row was created from it, even one the caller cannot open."
    )


class ActionOption(BaseModel):
    id: str
    name: str


class ActionTarget(BaseModel):
    """A database the caller can add rows to, with the properties an action item fills."""

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int
    assignee_property_id: str | None
    due_property_id: str | None
    type_property_id: str | None
    type_options: list[ActionOption]


class MeetingActions(BaseModel):
    items: list[ActionProposal]
    targets: list[ActionTarget]


class ActionApproval(BaseModel):
    id: str = Field(description="The `id` of the proposal.")
    title: Title
    values: dict[str, Any] = Field(default={}, description="Keyed by property id.")


class MeetingActionsApprove(BaseModel):
    database_id: uuid.UUID
    items: list[ActionApproval] = Field(min_length=1, max_length=MAX_APPROVALS)


class MeetingActionsApproved(BaseModel):
    rows: list[ActionRow]
