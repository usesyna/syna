"""Translation of GitHub API objects into items.

The REST API and the webhook payloads describe issues, pull requests and comments with the
same objects, so both paths go through these functions and produce the same external ids.
"""

from dataclasses import dataclass
from typing import Any

from syna_connector_sdk import Author, Item, ItemDelete, ItemType

from .config import GitHubConfig


@dataclass(frozen=True)
class Repository:
    """What is kept from a repository object, whether it comes from the API or a webhook."""

    id: int
    full_name: str
    html_url: str
    default_branch: str
    #: Private and internal repositories alike: whatever is not open to everyone.
    private: bool

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Repository":
        return cls(
            id=data["id"],
            full_name=data["full_name"],
            html_url=data.get("html_url") or f"https://github.com/{data['full_name']}",
            default_branch=data.get("default_branch") or "main",
            private=bool(data.get("private")) or data.get("visibility") in ("private", "internal"),
        )


def repository_scope(repository_id: int) -> str:
    """Parent of every issue and pull request of a repository, like ``files_scope``.

    Comments stay children of their issue, so they go with it.
    """
    return f"{repository_id}:repository"


def revoke(repository_id: int) -> list[ItemDelete]:
    """Delete everything a repository left in Syna, without asking GitHub for anything.

    Every external id of a repository starts with its numeric id and ``#`` (issues,
    pull requests, comments) or ``:`` (files, releases), and always has: what
    goes is found by that, not by parents, so a comment stored before its issue
    and an issue stored before the repository was its parent go too.
    """
    return [
        ItemDelete(f"{repository_id}#", prefix=True),
        ItemDelete(f"{repository_id}:", prefix=True),
    ]


def files_scope(repository_id: int) -> str:
    """Parent of every file of a repository: deleting it deletes them all.

    No item has this identifier. It lets a whole repository be removed in one event.
    """
    return f"{repository_id}:files"


def releases_scope(repository_id: int) -> str:
    """Parent of every release of a repository, like ``files_scope``."""
    return f"{repository_id}:releases"


def issue_external_id(repository: Repository, number: int) -> str:
    """Identifier of an issue or a pull request, which share one numbering per repository.

    It is built on the numeric id of the repository, which survives a rename or a transfer
    of the repository, unlike its name.
    """
    return f"{repository.id}#{number}"


def comment_external_id(repository: Repository, comment_id: int) -> str:
    return f"{repository.id}#comment-{comment_id}"


def release_external_id(repository: Repository, release_id: int) -> str:
    return f"{repository.id}:release:{release_id}"


def is_pull_request_comment(comment: dict[str, Any]) -> bool:
    """A comment object does not say what it is attached to, except in its web address."""
    return "/pull/" in comment["html_url"]


def issue_number_of(comment: dict[str, Any]) -> int:
    return int(comment["issue_url"].rsplit("/", 1)[1])


def issue_item(
    repository: Repository, data: dict[str, Any], *, pull_request: bool, restricted: bool = False
) -> Item:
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
        if merged_at:
            metadata["merged_at"] = merged_at
        metadata["draft"] = bool(data.get("draft"))
        # Only its own shape tells the branch it comes from.
        if branch := (data.get("head") or {}).get("ref"):
            metadata["branch"] = branch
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
        parent_external_id=repository_scope(repository.id),
        parent_is_scope=True,
        restricted=restricted,
        metadata=metadata,
    )


def comment_item(repository: Repository, data: dict[str, Any], *, restricted: bool = False) -> Item:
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
        restricted=restricted,
        metadata={"repository": repository.full_name, "number": number},
    )


def release_item(repository: Repository, data: dict[str, Any], *, restricted: bool = False) -> Item:
    """The item of a published release."""
    return Item(
        external_id=release_external_id(repository, data["id"]),
        type="release",
        title=data.get("name") or data["tag_name"],
        body=data.get("body") or "",
        url=data["html_url"],
        author=_author(data.get("author")),
        created_at=data.get("published_at") or data.get("created_at"),
        parent_external_id=releases_scope(repository.id),
        parent_is_scope=True,
        restricted=restricted,
        metadata={
            "repository": repository.full_name,
            "tag": data["tag_name"],
            "prerelease": bool(data.get("prerelease")),
        },
    )


def hides(config: GitHubConfig, repository: Repository) -> bool:
    """Whether the settings leave the repository out because it is private."""
    return repository.private and config.private_repositories == "skip"


def restricts(config: GitHubConfig, repository: Repository) -> bool:
    """Whether what the repository holds is stored at the highest confidentiality level."""
    return repository.private and config.private_repositories == "restricted"


def _author(user: dict[str, Any] | None) -> Author | None:
    # Deleted accounts are reported as null.
    if not user:
        return None
    return Author(name=user["login"], external_id=str(user["id"]))
