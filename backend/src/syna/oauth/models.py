"""Registered OAuth clients, pending authorizations and the grants they lead to."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from syna.db import Base


class OAuthClient(Base):
    """A client registered itself (RFC 7591); its id is its ``client_id``."""

    __tablename__ = "oauth_clients"

    # The registration as accepted, without the secret.
    registration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Encrypted with ``syna.crypto``; NULL for a public client.
    client_secret: Mapped[str | None] = mapped_column(Text)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthAuthorization(Base):
    """A request waiting for the person's consent, then the code it was approved with."""

    __tablename__ = "oauth_authorizations"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("oauth_clients.id", ondelete="CASCADE"), index=True
    )
    redirect_uri: Mapped[str] = mapped_column(Text)
    redirect_uri_provided_explicitly: Mapped[bool] = mapped_column(Boolean)
    code_challenge: Mapped[str] = mapped_column(String(128))
    state: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    resource: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # The address the request came from: how many may wait for an answer is limited.
    source_ip: Mapped[str | None] = mapped_column(String(45), index=True)
    # Set when the person approves.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    read_only: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    include_conversations: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # The token the code was exchanged for, kept until the code expires: a second exchange
    # of the same code, with the right client and verifier, revokes it.
    token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="CASCADE")
    )


class OAuthGrant(Base):
    """The refresh state of a personal access token issued to an OAuth client."""

    __tablename__ = "oauth_grants"

    token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personal_access_tokens.id", ondelete="CASCADE"), unique=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("oauth_clients.id", ondelete="CASCADE"), index=True
    )
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Every refresh token of the grant carries the same secret and a generation, signed: a
    # signed one of an earlier generation was spent (``syna.oauth.provider``). NULL for a
    # grant made before families, until its next refresh.
    family_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    generation: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # The access token on the token row authenticates on the MCP server until then.
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resource: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))


class OAuthSpentRefreshToken(Base):
    """A refresh token replaced within the grace of a retry, to tell a lost response from
    a stolen copy; older ones are no longer needed here."""

    __tablename__ = "oauth_spent_refresh_tokens"

    grant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("oauth_grants.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    rotated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
