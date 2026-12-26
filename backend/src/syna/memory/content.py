"""What callers hand to the memory service, and the hash that detects a change."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from syna.auth.principal import Principal

EXCERPT_LENGTH = 280


class Author(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    name: str | None = None
    external_id: str | None = None


class SourceItem(BaseModel):
    """The content of a source item.

    Field names follow ``syna_connector_sdk.Item``, so the connector engine
    converts one directly (see ``syna.connections.engine.storable``).
    The project and the level are not here: the caller that knows the audience
    (a connection, the ingest API) passes them separately.
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    external_id: str | None = Field(default=None, min_length=1, max_length=512)
    type: str = Field(default="document", pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    title: str | None = None
    body: str = ""
    body_format: Literal["markdown", "text"] = "markdown"
    url: str | None = Field(default=None, max_length=2048)
    author: Author | None = None
    created_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    parent_external_id: str | None = Field(default=None, max_length=512)
    # The parent only groups items in the source and is never sent as one (see the SDK).
    parent_is_scope: bool = False
    labels: tuple[str, ...] = ()
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


# In the metadata of a transcript, the messages it was made from: bookkeeping of
# ``syna.messaging.mirror``, neither shown nor part of the content.
HELD_MESSAGES = "held_messages"


def shown_metadata(metadata: dict | None) -> dict:
    return {key: value for key, value in (metadata or {}).items() if key != HELD_MESSAGES}


@dataclass(frozen=True, slots=True)
class Provenance:
    """Who wrote a row into the memory: the user, the token and the client they used."""

    user_id: uuid.UUID | None = None
    token_id: uuid.UUID | None = None
    client_name: str | None = None
    is_agent: bool = False

    @classmethod
    def of(cls, principal: Principal, client_name: str | None = None) -> Self:
        return cls(principal.user_id, principal.token_id, client_name)


UNKNOWN_WRITER = Provenance()


def content_hash(
    *,
    item_type: str,
    title: str | None,
    body: str,
    body_format: str = "markdown",
    url: str | None = None,
    author_name: str | None = None,
    author_external_id: str | None = None,
    labels: tuple[str, ...] | list[str] = (),
    metadata: dict | None = None,
    parent_external_id: str | None = None,
) -> str:
    """SHA-256 of everything a source says about an item, timestamps excluded."""
    canonical = json.dumps(
        [
            item_type,
            title,
            body,
            body_format,
            url,
            author_name,
            author_external_id,
            list(labels),
            shown_metadata(metadata),
            parent_external_id,
        ],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def excerpt(text: str | None, length: int = EXCERPT_LENGTH) -> str:
    """The first characters of a text on one line, for lists and evidence."""
    flat = " ".join((text or "").split())
    return flat if len(flat) <= length else flat[: length - 1].rstrip() + "…"
