"""Accounts, browser sessions, devices with the app, two-step verification, passkeys, identity
providers and access tokens."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Dialect,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from syna import language
from syna.db import Base, UpdatedAtMixin, string_enum


class UserKind(enum.StrEnum):
    PERSON = "person"
    # A bot of a workspace (``syna.messaging.bots``): it signs in only with its tokens and
    # reaches nothing but the messaging API of the conversations it was added to.
    BOT = "bot"


#: The name of every deleted account, as it is stored.
DELETED_NAME = "Deleted account"
_DELETED_NAMES = {"it": "Account eliminato"}


def shown_name(name: str | None) -> str | None:
    """A stored name as it is read: that of a deleted account in the reader's language."""
    return _DELETED_NAMES.get(language.current(), name) if name == DELETED_NAME else name


class PersonName(TypeDecorator[str]):
    """A column with the name of a person (:func:`shown_name`)."""

    impl = String
    cache_ok = True

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        return shown_name(value)


class PersonNameText(PersonName):
    """The same, without a length."""

    impl = Text


class User(UpdatedAtMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("text_size IN (90, 100, 110, 125)", name="text_size_known"),
    )

    email: Mapped[str] = mapped_column(String(320), unique=True)
    kind: Mapped[UserKind] = mapped_column(
        string_enum(UserKind, "kind"), server_default=UserKind.PERSON.value
    )
    name: Mapped[str] = mapped_column(PersonName(120))
    # NULL for an account created through single sign-on until its owner sets a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # What authenticators keep with the passkeys of this account (``syna.auth.passkeys``):
    # random bytes set with the first passkey, never the e-mail or the id.
    passkey_handle: Mapped[bytes | None] = mapped_column(LargeBinary, unique=True)
    is_instance_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # A deactivated account cannot sign in and is left out of every access scope.
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    # Language of the interface ("en", "it"); NULL follows the browser.
    language: Mapped[str | None] = mapped_column(String(8))
    # Size of the interface text, in percent of the default; the same on every device.
    text_size: Mapped[int] = mapped_column(Integer, server_default=text("100"))
    # Where the person's device says they are, an IANA name; NULL until one said it.
    time_zone: Mapped[str | None] = mapped_column(String(64))
    # Set as away by hand: shown as away while connected, until set active again.
    away: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # The person's own meeting link (a Zoom personal room), posted when they start a call
    # (``syna.messaging.calls``). Https, without credentials.
    meeting_link: Mapped[str | None] = mapped_column(String(1000))
    # The storage key of the person's profile photo (``syna.avatars``), or NULL for initials.
    avatar_key: Mapped[str | None] = mapped_column(String(200))
    # Two-step verification (``syna.auth.two_step``). The secret is encrypted with
    # ``syna.crypto``; it is set and inactive while the person is setting it up.
    totp_secret: Mapped[str | None] = mapped_column(Text)
    two_step_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The time step of the last accepted code: an older or equal one is refused.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    # When its person deleted it (``syna.deletion``). The row stays without anything
    # of theirs, to sign what they wrote in the workspaces of ``deleted_from``.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_from: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))

    @property
    def two_step_enabled(self) -> bool:
        return self.two_step_enabled_at is not None

    @property
    def has_password(self) -> bool:
        return self.password_hash is not None

    @property
    def avatar_url(self) -> str | None:
        return avatar_url(self.id, self.avatar_key)


def avatar_url(user_id: uuid.UUID, avatar_key: str | None) -> str | None:
    """Where the person's photo is served, with its version: a new photo, a new address."""
    if avatar_key is None:
        return None
    version = avatar_key.rpartition("/")[2].partition("-")[0]
    return f"/api/v1/users/{user_id}/avatar?v={version}"


class SessionMethod(enum.StrEnum):
    PASSWORD = "password"
    # Single sign-on: the identity provider is responsible for the second factor.
    OIDC = "oidc"
    # A passkey, with the person verified by the device (``syna.auth.passkeys``).
    PASSKEY = "passkey"


class UserSession(Base):
    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    method: Mapped[SessionMethod] = mapped_column(
        string_enum(SessionMethod, "method"), server_default=SessionMethod.PASSWORD.value
    )
    # When a second step was last confirmed in this session (sign-in or later).
    two_step_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The PKCE challenge of the app this browser was signed in to for, and nothing else: the
    # session ends when that app comes in.
    for_app: Mapped[str | None] = mapped_column(String(43))


class AppDevice(Base):
    """The Syna app on a phone, a tablet or a computer (``syna.auth.app_access``): what it
    signs in with, on top of a session of its own. Whatever ends the session ends the device.
    """

    __tablename__ = "app_devices"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), unique=True
    )
    # Given by the person when they let the app in.
    name: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str] = mapped_column(String(16))
    access_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # A refresh token has two halves: the first is the same for the life of the device, the
    # second changes at every use. The right first half with a second one that is no longer
    # good is a token used before.
    family_hash: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_hash: Mapped[str] = mapped_column(String(64))
    # The second half used last and when: good again for a moment, for an answer that got lost.
    used_hash: Mapped[str | None] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Random, new at every refresh: with the token used it makes the present ones, so that a
    # repeat gets them again and who holds an old token and the key of the instance does not.
    rotation: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class AppCode(Base):
    """What the browser hands to the app once the person lets it in: single use, a minute."""

    __tablename__ = "app_codes"

    # The browser session that let the app in: the code ends with it.
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # PKCE, S256: only the app that asked knows the verifier.
    challenge: Mapped[str] = mapped_column(String(43))
    name: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SocketTicket(Base):
    """Opens one WebSocket, once, for an app that has no cookie to send with it."""

    __tablename__ = "socket_tickets"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    ticket_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The path of the socket under /api/v1.
    path: Mapped[str] = mapped_column(String(200))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TwoStepChallenge(Base):
    """The proof that the password was right, waiting for the second step. It is not a session."""

    __tablename__ = "two_step_challenges"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdentityProvider(UpdatedAtMixin, Base):
    """An OpenID Connect provider people sign in with, managed by the instance admin."""

    __tablename__ = "identity_providers"

    name: Mapped[str] = mapped_column(String(120))
    issuer: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(255))
    # Encrypted with syna.crypto; never returned by the API.
    client_secret: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    # Email domains whose people get an account on their first sign-in, and whose
    # existing accounts this provider may sign in to.
    allowed_domains: Mapped[list[str]] = mapped_column(
        ARRAY(String(253)), server_default=text("'{}'")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


class IdentityLink(Base):
    """A person at an identity provider (issuer and subject) and their account."""

    __tablename__ = "identity_links"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(255))


class PersonalAccessToken(Base):
    """Take FOR UPDATE on an existing row before changing its access or credential."""

    __tablename__ = "personal_access_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # NULL means every workspace of the owner. Deleting the workspace deletes the
    # token: it must never widen to all workspaces.
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    read_only: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Optional limits on top of the scope of the owner. NULL means no limit. Ids of
    # projects that no longer exist simply match nothing, so the limit never widens.
    project_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    max_level_rank: Mapped[int | None] = mapped_column(Integer)
    # Content restricted to an audience (private channels, direct conversations) is
    # out of reach of a token unless it was created with this option.
    include_conversations: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Tool calls made through the MCP server with this token.
    mcp_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_mcp_client: Mapped[str | None] = mapped_column(String(120))
    # Display hint only. Older tokens have only a hash so have no suffix to display.
    suffix: Mapped[str | None] = mapped_column(String(4))


class Passkey(Base):
    """A WebAuthn credential that signs a person in to their local account."""

    __tablename__ = "passkeys"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    credential_id: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    # The COSE public key, as the authenticator gave it at registration.
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    # The signature counter of the last accepted sign-in; 0 for authenticators without one.
    sign_count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    transports: Mapped[list[str]] = mapped_column(ARRAY(String(32)), server_default=text("'{}'"))
    # Given by the person, to tell their passkeys apart.
    name: Mapped[str] = mapped_column(String(120))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The model of the authenticator, when it says so.
    aaguid: Mapped[str | None] = mapped_column(String(36))
    # The backup flags: whether the passkey may be synced between devices, and whether it is.
    backup_eligible: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    backed_up: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class PasskeyPurpose(enum.StrEnum):
    REGISTRATION = "registration"
    SIGN_IN = "sign_in"


class PasskeyChallenge(Base):
    """A challenge waiting for the answer of an authenticator: single use and short-lived.

    The browser that asked holds the token in a cookie; only its hash is stored.
    """

    __tablename__ = "passkey_challenges"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[PasskeyPurpose] = mapped_column(string_enum(PasskeyPurpose, "purpose"))
    challenge: Mapped[bytes] = mapped_column(LargeBinary)
    # Registration only: the account adding a passkey and the session it confirmed from.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
