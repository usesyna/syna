"""Request and response bodies of bots and integrations."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from syna.memory.schemas import RelatedItem
from syna.messaging.integration_models import BotDeliveryStatus, WebhookAuth
from syna.messaging.schemas import MessageOut
from syna.pages.schemas import PageMention, PageWhiteboard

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
    is_agent: bool = Field(
        default=False, description="It is an agent of the workspace (`/workspaces/{id}/agents`)."
    )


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


# --- Slash commands ---------------------------------------------------------

CommandName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$"
    ),
]


class CommandIn(BaseModel):
    name: CommandName = Field(
        description="Typed after the slash: lowercase letters, digits, - and _."
    )
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    argument_hint: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = Field(
        default="", description="What to type after the name, e.g. `[environment]`."
    )


class CommandOut(BaseModel):
    name: str
    description: str
    argument_hint: str


class ConversationCommandOut(CommandOut):
    bot: BotProfile = Field(description="The bot that answers it.")


class CommandInvoke(BaseModel):
    text: Annotated[str, StringConstraints(max_length=4100)] = Field(
        description="What the person typed, starting with `/name`."
    )
    thread_root_id: uuid.UUID | None = Field(
        default=None, description="The thread the command was typed in."
    )


class CommandInvoked(BaseModel):
    """The command was handed to its bot; nothing was posted."""

    invocation_id: uuid.UUID
    command: str
    bot: BotProfile
    expires_at: datetime = Field(description="Until when the bot can answer.")


class CommandResponse(BaseModel):
    handle: Annotated[str, StringConstraints(min_length=1, max_length=200)] = Field(
        description="The `response_handle` of the `command.invoked` event."
    )
    body: Annotated[str, StringConstraints(max_length=40_000)] = Field(
        description="Markdown, with references as in messages."
    )
    visibility: Literal["ephemeral", "conversation"] = Field(
        default="ephemeral",
        description="`ephemeral`: only the person who invoked the command sees it, live, and "
        "it is never stored. `conversation`: a message of the bot, in the thread of the "
        "command.",
    )


class CommandResponseOut(BaseModel):
    visibility: Literal["ephemeral", "conversation"]
    message: MessageOut | None = Field(description="The message posted, for `conversation`.")


class BotSelf(BotProfile):
    """The bot as it sees itself through its own token."""

    commands: list[CommandOut] = Field(description="The slash commands it registered.")


class BotUserName(BaseModel):
    """A person of one of the bot's conversations, as the bot may name them."""

    id: uuid.UUID
    name: str


# --- Incoming webhooks ------------------------------------------------------

WebhookName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class IncomingWebhookCreate(BaseModel):
    name: WebhookName
    display_name: WebhookName | None = Field(
        default=None, description="Shown as the author of its posts instead of the name."
    )
    icon: Avatar = ""
    auth: WebhookAuth = Field(
        default=WebhookAuth.SIGNATURE,
        description="`signature`: `X-Syna-Timestamp` and `X-Syna-Signature` (`sha256=` and the "
        "hex HMAC-SHA256 of `<timestamp>.<raw body>`), each signature accepted once. `header`: "
        "the secret in `Authorization: Bearer`.",
    )


class IncomingWebhookUpdate(BaseModel):
    name: WebhookName | None = None
    display_name: WebhookName | None = None
    icon: Avatar | None = None
    paused: bool | None = Field(
        default=None, description="A paused webhook answers 409 `webhook.paused`."
    )


class IncomingWebhookOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    name: str
    display_name: str | None
    icon: str
    auth: WebhookAuth
    url: str = Field(description="The address to POST to: keep it private.")
    email: str | None = Field(
        description="Mail sent here is posted in the channel: keep it private. Null while the "
        "instance receives no mail."
    )
    paused: bool
    created_by_id: uuid.UUID | None
    created_at: datetime
    last_used_at: datetime | None


class IncomingWebhookCreated(IncomingWebhookOut):
    secret: str = Field(description="Shown only once: it is stored encrypted.")


class IncomingWebhookDeliveryOut(BaseModel):
    """A request the webhook received. Never its content."""

    at: datetime
    outcome: str = Field(
        description="`posted`, `rejected` (authentication failed), `paused`, `rate_limited`, "
        "`invalid` (not a usable payload) or `archived` (the channel is archived)."
    )
    status_code: int
    size: int = Field(description="Bytes of the body.")


class IncomingWebhookPosted(BaseModel):
    message_id: uuid.UUID


# --- References -------------------------------------------------------------


class MessageCitation(BaseModel):
    """A memory item a message cites, as the caller may see it: ``item`` has no title or
    excerpt unless its state is ``available``."""

    item_id: uuid.UUID = Field(description="The id written in the message.")
    item: RelatedItem
    page_id: uuid.UUID | None = Field(
        description="Set when the item is the mirror of a page: open that page."
    )
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the item is the mirror of a whiteboard: open that whiteboard. "
        "`page_id` is then null."
    )


class MessageReferences(BaseModel):
    citations: list[MessageCitation] = Field(description="In the order of the message.")
    pages: list[PageMention] = Field(
        description="The pages the message links to, databases among them."
    )
    whiteboards: list[PageWhiteboard] = Field(
        description="The whiteboards the message links to, resolved like the pages."
    )
