"""Translation of GitHub API objects into items.

The REST API and the webhook payloads describe issues, pull requests and comments with the
same objects, so both paths go through these functions and produce the same external ids.
"""

from dataclasses import dataclass
from typing import Any

from syna_connector_sdk import Author, Item, ItemType


@dataclass(frozen=True)
class Repository:
    """The two things kept from a repository object."""

    id: int
    full_name: str

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Repository":
        return cls(id=data["id"], full_name=data["full_name"])


def issue_external_id(repository: Repository, number: int) -> str:
    """Identifier of an issue or a pull request, which share one numbering per repository.

    It is built on the numeric id of the repository, which survives a rename or a transfer
    of the repository, unlike its name.
    """
    return f"{repository.id}#{number}"


def comment_external_id(repository: Repository, comment_id: int) -> str:
    return f"{repository.id}#comment-{comment_id}"


def is_pull_request_comment(comment: dict[str, Any]) -> bool:
    """A comment object does not say what it is attached to, except in its web address."""
    return "/pull/" in comment["html_url"]


def issue_number_of(comment: dict[str, Any]) -> int:
    return int(comment["issue_url"].rsplit("/", 1)[1])


def issue_item(repository: Repository, data: dict[str, Any], *, pull_request: bool) -> Item:
    """Build the item of an issue or of a pull request.

    A pull request arrives either in its own shape (``pull_request`` webhook) or as an issue
    carrying a ``pull_request`` key (issue listings); merge details are read from both.
    """
    metadata: dict[str, Any] = {
        "repository": repository.full_name,
        "number": data["number"],
        "state": data["state"],
        "assignees": [user["login"] for user in data.get("assignees") or []],
    }
    if data.get("milestone"):
        metadata["milestone"] = data["milestone"]["title"]
    if pull_request:
        merged_at = data.get("merged_at") or (data.get("pull_request") or {}).get("merged_at")
        metadata["merged"] = bool(merged_at)
        metadata["draft"] = bool(data.get("draft"))
    elif data.get("state_reason"):
        metadata["state_reason"] = data["state_reason"]
    return Item(
        external_id=issue_external_id(repository, data["number"]),
        type=ItemType.PULL_REQUEST if pull_request else ItemType.ISSUE,
        title=data["title"],
        body=data.get("body") or "",
        url=data["html_url"],
        author=_author(data.get("user")),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        labels=[label["name"] for label in data.get("labels") or []],
        metadata=metadata,
    )


def comment_item(repository: Repository, data: dict[str, Any]) -> Item:
    number = issue_number_of(data)
    return Item(
        external_id=comment_external_id(repository, data["id"]),
        type=ItemType.COMMENT,
        body=data.get("body") or "",
        url=data["html_url"],
        author=_author(data.get("user")),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        parent_external_id=issue_external_id(repository, number),
        metadata={"repository": repository.full_name, "number": number},
    )


def _author(user: dict[str, Any] | None) -> Author | None:
    # Deleted accounts are reported as null.
    if not user:
        return None
    return Author(name=user["login"], external_id=str(user["id"]))
