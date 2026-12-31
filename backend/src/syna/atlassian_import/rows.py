"""What the plans of both products are made of: the outcome of an element, the files to store,
and how a text becomes a stored document. Pure, like the plans (``confluence.plan``,
``jira.plan``), so that an analysis may use them without a workspace.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from syna.atlassian_import.model import Attachment
from syna.atlassian_import.text import Json
from syna.atlassian_import.text.blocks import Ids, container, content_node, text_node

MAX_TITLE = 255
MAX_NAME = 120


@dataclass(frozen=True, slots=True)
class Outcome:
    """What becomes of one element: ``code`` None when it is the same."""

    kind: str
    source_id: str
    code: str | None = None
    missing: bool = False
    target_id: uuid.UUID | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FilePlan:
    """A version of a file, to be stored under ``id`` (``content.store``)."""

    id: uuid.UUID
    attachment_id: str
    version: int
    source_id: str
    name: str
    media_type: str | None
    at: Any
    author_id: uuid.UUID | None
    # As ``ImportAsset.origin``.
    origin: dict[str, Any]


def attachment_source(file_id: str, version: int | None = None) -> str:
    """How a file is named among the objects of an import, or an earlier version of it."""
    return file_id if version is None else f"{file_id}@{version}"


def attachment_url(attachment_id: uuid.UUID) -> str:
    return f"/api/v1/attachments/{attachment_id}/content"


def refused(attachment: Attachment, max_bytes: int) -> str | None:
    """Why a file does not come, as a code; None when it does."""
    if not attachment.present:
        return "attachment.not_in_backup"
    if attachment.size is not None and attachment.size > max_bytes:
        return "attachment.too_large"
    return None


def counted(codes: Iterable[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for code in codes:
        found[code] = found.get(code, 0) + 1
    return found


def mentioned(body: list[Json]) -> list[uuid.UUID]:
    """The accounts a comment names (``Comment.mentioned_user_ids``)."""
    found = {uuid.UUID(node["attrs"]["userId"]) for node in body if node["type"] == "userMention"}
    return sorted(found)


def folded(ids: Ids, title: str, blocks: list[Json]) -> Json:
    """Some blocks under a title that opens and closes."""
    return container(ids, content_node("toggleListItem", [text_node(title, {})]), blocks)


def with_blocks(document: Json, blocks: list[Json]) -> Json:
    """The document with some blocks after its own."""
    if not blocks:
        return document
    groups = document.get("content") or [{"type": "blockGroup", "content": []}]
    group = groups[0]
    return {
        **document,
        "content": [{**group, "content": [*group.get("content", []), *blocks]}, *groups[1:]],
    }


def stored(content: Json) -> tuple[bytes, str, Json | None]:
    """A page as it is kept: its Yjs document, its words and its snapshot."""
    # Not at the top: whoever only reads outcomes does without it.
    from syna.pages import document

    doc = document.load(None)
    document.replace_content(doc, content)
    text, snapshot = document.derive(doc)
    return doc.get_update(), text.replace("\x00", ""), snapshot
