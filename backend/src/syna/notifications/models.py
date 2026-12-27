"""The notifications of each person and what they chose about being notified."""

import uuid
from datetime import datetime, time

from sqlalchemy import (
    ARRAY,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base, UpdatedAtMixin


class Notification(Base):
    """An entry of the notification centre of a person.

    It stores references, never text: ``source`` is where it happened (a
    conversation, a page), ``target`` what it is about (a message, a comment,
    the conversation itself). What is shown is rendered from them when the list
    is read, through the access the person has at that moment; an entry whose
    source they can no longer read is left out of lists and counts.
    ``conversation_id`` and ``message_id`` repeat the references of messaging
    so that the entry goes with the conversation or the message.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "message_id"),
        UniqueConstraint("user_id", "kind", "target_type", "target_id"),
        Index(None, "user_id", "created_at"),
        Index(
            "ix_notifications_unread",
            "user_id",
            "conversation_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        Index(
            "ix_notifications_unread_source",
            "user_id",
            "source_type",
            "source_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        Index(None, "source_id"),
        Index(None, "thread_id", postgresql_where=text("thread_id IS NOT NULL")),
        Index(
            "ix_notifications_email_pending",
            "created_at",
            postgresql_where=text("emailed_at IS NULL AND read_at IS NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Registered by the domain that produces it (syna.notifications.registry).
    kind: Mapped[str] = mapped_column(String(40))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_type: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[uuid.UUID] = mapped_column()
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[uuid.UUID] = mapped_column()
    # The thread it belongs to: the first message of a thread, a comment thread.
    thread_id: Mapped[uuid.UUID | None] = mapped_column()
    # Set once the e-mail step is over for it: sent, or not needed.
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PushSubscription(Base):
    """A device of a person that receives push notifications (Web Push).

    It lives as long as the browser session that registered it: signing out, ending the
    session, changing the password or deactivating the account removes it.
    """

    __tablename__ = "push_subscriptions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    # The address of the push service for this device: a capability URL.
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    # The keys of the browser (``p256dh``, ``auth``), encrypted with syna.crypto.
    p256dh: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(80), server_default="")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationSettings(UpdatedAtMixin, Base):
    """What a person chose about being notified outside the app. No row: the defaults."""

    __tablename__ = "notification_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    email_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Minutes a notification stays unread before it is sent by e-mail.
    email_delay_minutes: Mapped[int] = mapped_column(Integer, server_default=text("10"))
    push_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # ``summary`` or ``full``; NULL follows the default of each workspace.
    message_text: Mapped[str | None] = mapped_column(String(16))
    # Do not disturb, every day between two times of ``time_zone`` (may span midnight).
    quiet_from: Mapped[time | None] = mapped_column(Time)
    quiet_until: Mapped[time | None] = mapped_column(Time)
    time_zone: Mapped[str] = mapped_column(String(64), server_default="UTC")
    # Whether the person chose it: UTC is also what is there before.
    time_zone_chosen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Nothing leaves the app until then.
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A message of their conversations holding one of these words notifies them.
    keywords: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # The morning briefing on Home, and the projects it leaves out.
    briefing_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    briefing_hidden_projects: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid), server_default=text("'{}'")
    )
