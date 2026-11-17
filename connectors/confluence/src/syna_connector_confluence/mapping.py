"""Translation of Confluence API objects into items.

The sync and the webhook both read pages and comments from the REST API, so both paths go
through these functions and produce the same external ids.
"""

from collections.abc import Mapping
from typing import Any

from syna_connector_sdk import Author, Item, ItemType

from .storage import storage_to_markdown

#: What is read of a page. Restrictions are expanded to tell who can see it.
PAGE_EXPAND = ",".join(
    (
        "body.storage",
        "version",
        "space",
        "history",
        "ancestors",
        "metadata.labels",
        "restrictions.read.restrictions.user",
        "restrictions.read.restrictions.group",
    )
)
COMMENT_EXPAND = ",".join(
    (
        "body.storage",
        "version",
        "history",
        "container",
        "ancestors",
        "extensions.inlineProperties",
        "extensions.resolution",
    )
)
#: What is read of a page to know its space, its address and who can see it.
INFO_EXPAND = ",".join(
    (
        "space",
        "ancestors",
        "restrictions.read.restrictions.user",
        "restrictions.read.restrictions.group",
    )
)

KINDS = ("page", "blogpost")


def content_external_id(content_id: str | int) -> str:
    """Identifier of a page or a blog post: its content id, which survives a move."""
    return str(content_id)


def comment_external_id(comment_id: str | int) -> str:
    return f"comment-{comment_id}"


def has_restrictions(restrictions: Mapping[str, Any] | None) -> bool:
    """Whether a ``{"user": ..., "group": ...}`` restriction object names anybody."""
    return any(
        ((restrictions or {}).get(who) or {}).get("results")
        or ((restrictions or {}).get(who) or {}).get("size")
        for who in ("user", "group")
    )


def is_restricted(content: Mapping[str, Any]) -> bool:
    """Whether the page itself limits who can view it.

    The audience of a connection is wider than such a limit: the page is skipped, or imported
    with ``restricted=True`` when the admin chose so. Limits set on ancestors are checked
    separately by the connector.
    """
    read = (content.get("restrictions") or {}).get("read") or {}
    return has_restrictions(read.get("restrictions"))


def page_url(site: str, content: Mapping[str, Any]) -> str:
    webui = (content.get("_links") or {}).get("webui")
    if webui:
        return f"{site}/wiki{webui}"
    space = (content.get("space") or {}).get("key", "")
    return f"{site}/wiki/spaces/{space}/pages/{content['id']}"


def content_item(
    site: str,
    data: Mapping[str, Any],
    names: Mapping[str, str],
    restricted: bool = False,
) -> Item:
    version = data.get("version") or {}
    history = data.get("history") or {}
    space = data.get("space") or {}
    ancestors = data.get("ancestors") or []
    labels = ((data.get("metadata") or {}).get("labels") or {}).get("results") or []
    metadata: dict[str, Any] = {
        "kind": data["type"],
        "space": space.get("key"),
        "space_name": space.get("name"),
        "ancestors": [ancestor.get("title") for ancestor in ancestors],
        "version": version.get("number"),
    }
    parents = [a for a in ancestors if a.get("type") == "page"]
    if parents and ancestors[-1].get("type") == "page":
        metadata["parent_id"] = str(parents[-1]["id"])
    if (version.get("by") or {}).get("displayName"):
        metadata["last_modified_by"] = version["by"]["displayName"]
    return Item(
        external_id=content_external_id(data["id"]),
        type=ItemType.DOCUMENT,
        title=data.get("title") or None,
        body=storage_to_markdown(
            ((data.get("body") or {}).get("storage") or {}).get("value", ""), site=site, names=names
        ),
        url=page_url(site, data),
        author=_author(history.get("createdBy")),
        created_at=history.get("createdDate") or version.get("when"),
        updated_at=version.get("when"),
        labels=[label["name"] for label in labels if label.get("name")],
        restricted=restricted,
        metadata=metadata,
    )


def comment_item(
    site: str,
    data: Mapping[str, Any],
    page_id: str,
    page_title: str,
    page_address: str,
    space: str,
    names: Mapping[str, str],
    restricted: bool = False,
) -> Item:
    version = data.get("version") or {}
    history = data.get("history") or {}
    extensions = data.get("extensions") or {}
    body = storage_to_markdown(
        ((data.get("body") or {}).get("storage") or {}).get("value", ""), site=site, names=names
    )
    selection = ((extensions.get("inlineProperties") or {}).get("originalSelection") or "").strip()
    if selection:
        # An inline comment is about a passage: keep it, or the comment alone says little.
        quoted = "\n".join(f"> {line}".rstrip() for line in selection.splitlines())
        body = f"{quoted}\n\n{body}".strip()
    metadata: dict[str, Any] = {
        "space": space,
        "page": page_title,
        "location": extensions.get("location") or "footer",
    }
    resolution = (extensions.get("resolution") or {}).get("status")
    if resolution:
        metadata["resolution"] = resolution
    replied = data.get("ancestors") or []
    if replied:
        metadata["reply_to"] = comment_external_id(replied[-1]["id"])
    return Item(
        external_id=comment_external_id(data["id"]),
        type=ItemType.COMMENT,
        body=body,
        url=f"{page_address}?focusedCommentId={data['id']}",
        author=_author(history.get("createdBy")),
        created_at=history.get("createdDate") or version.get("when"),
        updated_at=version.get("when"),
        parent_external_id=content_external_id(page_id),
        restricted=restricted,
        metadata=metadata,
    )


def _author(user: Mapping[str, Any] | None) -> Author | None:
    # Anonymous and deleted users come without a usable name.
    if not user or not user.get("displayName"):
        return None
    return Author(name=user["displayName"], external_id=user.get("accountId"))
