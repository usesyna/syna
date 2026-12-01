"""What a connector emits: items, and the events that carry them to the engine."""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

#: Sync position of a connection: a JSON object whose shape belongs to the connector.
Cursor = dict[str, Any]


class ItemType(StrEnum):
    """Well-known item types. Prefer one of these; any other snake_case name is accepted."""

    ISSUE = "issue"
    PULL_REQUEST = "pull_request"
    COMMENT = "comment"
    MESSAGE = "message"
    DOCUMENT = "document"
    EMAIL = "email"
    TRANSCRIPT = "transcript"


class Author(BaseModel):
    """Who wrote an item in the source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, description="Display name.")
    external_id: str | None = Field(default=None, description="Identifier in the source.")


class Item(BaseModel):
    """One piece of content imported from a source.

    The project and the confidentiality level are not here on purpose: they belong to the
    connection and are assigned by the core. Unknown fields are rejected.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    external_id: str = Field(
        min_length=1,
        description=(
            "Stable identifier, unique within a connection. The same source object must always "
            "get the same value, from a pull and from a webhook alike."
        ),
    )
    type: str = Field(pattern=r"^[a-z][a-z0-9_]*$", description="An ItemType or a custom name.")
    title: str | None = Field(default=None, description="Leave empty for comments and messages.")
    body: str = ""
    body_format: Literal["markdown", "text"] = "markdown"
    url: str | None = Field(default=None, description="Where a person opens it in the source.")
    author: Author | None = None
    created_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    parent_external_id: str | None = Field(
        default=None,
        description="The item this one replies to or belongs to (thread, commented issue).",
    )
    parent_is_scope: bool = Field(
        default=False,
        description=(
            "True when parent_external_id names a container the source never sends as an "
            "item (a repository, a channel, a folder): it only groups items, so that deleting "
            "it deletes them, and no item waits for it."
        ),
    )
    labels: tuple[str, ...] = ()
    restricted: bool = Field(
        default=False,
        description=(
            "True when the source restricts this item to fewer people than the scope of the "
            "connection. The core raises the confidentiality level of such items."
        ),
    )
    metadata: dict[str, JsonValue] = Field(
        default_factory=dict, description="Source-specific details, JSON only."
    )


@dataclass(frozen=True)
class ItemUpsert:
    """Create the item, or replace the stored one that has the same external id."""

    item: Item


@dataclass(frozen=True)
class ItemDelete:
    """The item is gone from the source. Its descendants (by parent id) go with it.

    With ``prefix=True``, every item of the connection whose external id starts
    with ``external_id`` goes, with its descendants: for a connector whose ids
    name a container (a repository, a project), everything the container left,
    whatever was stored before its parent or by an older version.
    """

    external_id: str
    prefix: bool = False

    def __post_init__(self) -> None:
        if self.prefix and not self.external_id:
            raise ValueError("A prefix delete needs a non-empty prefix")


@dataclass(frozen=True)
class Checkpoint:
    """Everything emitted so far is complete: persist ``cursor`` and resume from it next time.

    The cursor is the whole position, not a delta. It is copied when the checkpoint is built,
    so the connector can keep mutating its own dictionary.
    """

    cursor: Cursor

    def __post_init__(self) -> None:
        try:
            snapshot = json.loads(json.dumps(self.cursor))
        except (TypeError, ValueError) as exc:
            raise TypeError(f"A cursor must be a JSON object: {exc}") from exc
        if not isinstance(snapshot, dict):
            raise TypeError("A cursor must be a JSON object")
        object.__setattr__(self, "cursor", snapshot)


#: What ``handle_webhook`` returns.
ItemEvent = ItemUpsert | ItemDelete
#: What ``pull`` yields.
Event = ItemUpsert | ItemDelete | Checkpoint
