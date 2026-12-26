"""Tables of bots and integrations: bots and the conversations they are in.

Imported by ``syna.messaging.models``, so they are part of the metadata like
every other table of the domain.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    exists,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column

from syna.agents.models import Agent
from syna.db import Base, UpdatedAtMixin, string_enum

__all__ = [
    "AssistantRequest",
    "Bot",
    "BotCommand",
    "BotDelivery",
    "BotDeliveryStatus",
    "CommandInvocation",
    "ConversationBot",
    "IncomingWebhook",
    "IncomingWebhookDelivery",
    "IntegrationThread",
    "LinkPreviewCache",
    "WebhookAuth",
]


class Bot(UpdatedAtMixin, Base):
    """A bot of a workspace, managed by its admins.

    It acts through an account of kind ``bot`` (``user_id``) whose tokens are
    personal access tokens; it has no workspace membership. It reads and writes
    only the conversations it was added to (:class:`ConversationBot`).
    """

    __tablename__ = "bots"
    __table_args__ = (
        # Target of the composite foreign key of conversation_bots.
        UniqueConstraint("workspace_id", "id"),
        # People tell bots apart by their name.
        UniqueConstraint("workspace_id", "name"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500), server_default="")
    # An emoji, or the ``:name:`` of a custom one. Never a remote image.
    avatar: Mapped[str] = mapped_column(String(64), server_default="")
    installed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # A deactivated bot's account is inactive too: its tokens and streams stop at once.
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # It was the account of an agent that was deleted: it signs what the agent posted, and
    # nothing else, for good.
    was_agent: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # Signed outgoing events (``syna.messaging.outgoing``). The secret is encrypted.
    events_url: Mapped[str | None] = mapped_column(String(2048))
    events_secret: Mapped[str | None] = mapped_column(Text)
    events_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why the events were paused, in plain language.
    events_pause_reason: Mapped[str | None] = mapped_column(String(300))
    # The current run of failed attempts: when it started and how long it is.
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(Integer, server_default="0")


# The account of an agent (``syna.agents``): it has no token and no settings of its own.
Bot.is_agent = column_property(
    exists().where(Agent.bot_id == Bot.id).correlate_except(Agent), expire_on_flush=False
)


class ConversationBot(Base):
    """A bot in a conversation. Removing it, or the bot, ends its access at once."""

    __tablename__ = "conversation_bots"
    __table_args__ = (
        UniqueConstraint("conversation_id", "bot_id"),
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["conversations.workspace_id", "conversations.id"],
            name="fk_conversation_bots_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "bot_id"],
            ["bots.workspace_id", "bots.id"],
            name="fk_conversation_bots_bot",
            ondelete="CASCADE",
        ),
        Index(None, "bot_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    conversation_id: Mapped[uuid.UUID] = mapped_column()
    bot_id: Mapped[uuid.UUID] = mapped_column()
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class BotDeliveryStatus(enum.StrEnum):
    # Waiting for its next attempt.
    PENDING = "pending"
    DELIVERED = "delivered"
    # Every attempt failed.
    FAILED = "failed"
    # Not sent: the events were paused or turned off, or the message was deleted meanwhile.
    DROPPED = "dropped"


class BotDelivery(Base):
    """A signed request carrying one event to a bot, and how it went.

    ``payload`` is what is sent (the event as the realtime stream carries it,
    which the bot may read anyway); it is cleared once the delivery is settled.
    The log keeps the status only.
    """

    __tablename__ = "bot_deliveries"
    __table_args__ = (
        Index(None, "bot_id", "created_at"),
        Index(
            "ix_bot_deliveries_pending",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(64))
    # The conversation an event of the bot's conversations comes from: once the bot is no
    # longer in it, what waits is dropped. Never shown in the log.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # What the payload carries the content of, as in ``realtime_events.subject``.
    subject: Mapped[str | None] = mapped_column(String(100))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[BotDeliveryStatus] = mapped_column(string_enum(BotDeliveryStatus, "status"))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The HTTP status of the last answer, when there was one.
    response_status: Mapped[int | None] = mapped_column(Integer)
    # What went wrong with the last attempt, in plain language.
    error: Mapped[str | None] = mapped_column(String(300))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BotCommand(Base):
    """A slash command a bot offers. Names are unique in the workspace."""

    __tablename__ = "bot_commands"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        ForeignKeyConstraint(
            ["workspace_id", "bot_id"],
            ["bots.workspace_id", "bots.id"],
            name="fk_bot_commands_bot",
            ondelete="CASCADE",
        ),
        Index(None, "bot_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    bot_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(200), server_default="")
    argument_hint: Mapped[str] = mapped_column(String(100), server_default="")


class CommandInvocation(Base):
    """A command a person invoked, and the handle its bot answers with (stored hashed)."""

    __tablename__ = "command_invocations"
    __table_args__ = (Index(None, "expires_at"),)

    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    thread_root_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    command: Mapped[str] = mapped_column(String(32))
    handle_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookAuth(enum.StrEnum):
    # The secret in ``Authorization: Bearer``.
    HEADER = "header"
    # A timestamped HMAC-SHA256 signature of the body.
    SIGNATURE = "signature"


class IncomingWebhook(UpdatedAtMixin, Base):
    """An address where an external system posts messages in a channel."""

    __tablename__ = "incoming_webhooks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["conversations.workspace_id", "conversations.id"],
            name="fk_incoming_webhooks_conversation",
            ondelete="CASCADE",
        ),
        Index(None, "conversation_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column()
    conversation_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(80))
    # Shown as the author of its posts instead of the name.
    display_name: Mapped[str | None] = mapped_column(String(80))
    icon: Mapped[str] = mapped_column(String(64), server_default="")
    auth: Mapped[WebhookAuth] = mapped_column(string_enum(WebhookAuth, "auth"))
    # Unguessable part of the address.
    hook_id: Mapped[str] = mapped_column(String(64), unique=True)
    # Encrypted with syna.crypto.
    secret: Mapped[str] = mapped_column(Text)
    # The secret part of its e-mail address (``syna.capture.mail``): mail sent there is
    # posted in the channel.
    mail_token: Mapped[str] = mapped_column(String(64), unique=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IncomingWebhookDelivery(Base):
    """A request received by a webhook: when, how it went, how large. Never its content."""

    __tablename__ = "incoming_webhook_deliveries"
    __table_args__ = (Index(None, "webhook_id", "created_at"),)

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incoming_webhooks.id", ondelete="CASCADE")
    )
    # posted, rejected, paused, rate_limited, invalid, archived.
    outcome: Mapped[str] = mapped_column(String(16))
    status_code: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(Integer)


class IntegrationThread(Base):
    """The thread an integration's posts with the same key go to."""

    __tablename__ = "integration_threads"
    __table_args__ = (UniqueConstraint("conversation_id", "source", "key"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(String(120))
    key: Mapped[str] = mapped_column(String(200))
    root_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )


class AssistantRequest(Base):
    """A question asked to the assistant by mentioning it, and the answer it got.

    The readers of the conversation when it was answered, its level and
    visibility then, and every item the answer was written from are kept
    (``syna.messaging.assistant``).
    """

    __tablename__ = "assistant_requests"
    __table_args__ = (
        Index(
            "ix_assistant_requests_open",
            "created_at",
            postgresql_where=text("status IN ('pending', 'answering')"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    thread_root_id: Mapped[uuid.UUID] = mapped_column()
    # pending, answering, done.
    status: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(32))
    reply_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    reader_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    level_rank: Mapped[int | None] = mapped_column(Integer)
    is_private: Mapped[bool | None] = mapped_column()
    # Every item an answer was written from (``AskResult.item_ids``): it is shown only to
    # a reader who can read all of them now. Null for answers written before they were
    # recorded, which are withheld.
    item_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LinkPreviewCache(Base):
    """The preview of an address, for every message of the instance that links to it.

    Nothing here says who posted the link or where. A failed fetch is kept too
    (``ok`` false), so an address is not fetched again before the cache expires.
    """

    __tablename__ = "link_preview_cache"
    __table_args__ = (Index(None, "fetched_at"),)

    # SHA-256 of the address.
    url_hash: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(Text)
    ok: Mapped[bool] = mapped_column()
    title: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(300))
    site_name: Mapped[str | None] = mapped_column(String(100))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
