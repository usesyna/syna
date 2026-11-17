"""Request and response bodies of bots and integrations."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from syna.messaging.integration_models import BotDeliveryStatus

BotName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
BotDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Avatar = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64, pattern=r"^\S*$")]
TokenName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

# --- Bots -------------------------------------------------------------------


class BotProfile(BaseModel):
    """What every member of the workspace sees of a bot, to tell it from a person."""

    id: uuid.UUID
    user_id: uuid.UUID = Field(description="Its account: the `author_id` of its messages.")
    workspace_id: uuid.UUID
    name: str
    description: str
    avatar: str = Field(description="An emoji, or the `:name:` of a custom one; may be empty.")
    active: bool = Field(description="False once an admin deactivated it.")


class BotOut(BotProfile):
    installed_by_id: uuid.UUID | None = Field(description="The admin who installed it.")
    created_at: datetime
    deactivated_at: datetime | None


class BotCreate(BaseModel):
    name: BotName
    description: BotDescription = ""
    avatar: Avatar = ""


class BotUpdate(BaseModel):
    name: BotName | None = None
    description: BotDescription | None = None
    avatar: Avatar | None = None


class BotTokenOut(BaseModel):
    id: uuid.UUID
    name: str
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class BotTokenCreate(BaseModel):
    name: TokenName
    expires_at: AwareDatetime | None = None


class BotTokenCreated(BotTokenOut):
    token: str = Field(
        description="Shown only once: it is stored hashed. Send it as `Authorization: Bearer`."
    )


class BotSelf(BotProfile):
    """The bot as it sees itself through its own token."""


# --- Outgoing events --------------------------------------------------------


class BotEventsUpdate(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)] = (
        Field(
            description="Where the signed events are sent: https on a public address, unless "
            "the operator allows the host (`SYNA_BOT_ALLOWED_HOSTS`)."
        )
    )


class BotEventsOut(BaseModel):
    """Where a bot receives its events and how the sending goes."""

    url: str | None = Field(description="Null when the bot receives no signed events.")
    active: bool = Field(description="An address is set and the events are not paused.")
    paused_at: datetime | None
    pause_reason: str | None = Field(description="Why the events were paused, in plain words.")
    failing_since: datetime | None = Field(description="Start of the current run of failures.")
    failure_count: int = Field(description="Failed attempts in a row.")
    secret: str | None = Field(
        description="The signing secret, only in the answer that created or rotated it: it is "
        "stored encrypted and never shown again."
    )


class BotDeliveryOut(BaseModel):
    """One event sent to a bot. Never its content."""

    id: uuid.UUID = Field(description="The `X-Syna-Delivery` header of the request.")
    event_type: str
    status: BotDeliveryStatus
    attempts: int
    response_status: int | None = Field(description="The status of the last answer, if any.")
    error: str | None = Field(description="What went wrong with the last attempt.")
    created_at: datetime
    last_attempt_at: datetime | None
    next_attempt_at: datetime | None
    delivered_at: datetime | None
