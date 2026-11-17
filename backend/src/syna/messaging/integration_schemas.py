"""Request and response bodies of bots and integrations."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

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
