"""GitHub API objects and a mocked GitHub, trimmed to the fields the connector reads."""

import base64
import hashlib
import time
from collections.abc import Iterable
from typing import Any

from syna_connector_github import GitHubConnector
from syna_connector_sdk import Item, ItemDelete, ItemUpsert, WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

API = "https://api.github.com"
REPO_ID = 1296269
SECRETS = {"access_token": "github_pat_TEST1234567890", "webhook_secret": "hook-s3cret-value"}
CONFIG = {"repositories": ["octo/app"]}


def user(login: str = "ada", user_id: int = 7) -> dict[str, Any]:
    return {"login": login, "id": user_id}


def repository(
    full_name: str = "octo/app", repo_id: int = REPO_ID, **fields: Any
) -> dict[str, Any]:
    return {
        "id": repo_id,
        "full_name": full_name,
        "description": f"About {full_name}",
        "html_url": f"https://github.com/{full_name}",
        "default_branch": "main",
        "private": False,
        **fields,
    }


def issue(
    number: int,
    updated_at: str = "2026-02-01T10:00:00Z",
    *,
    pull_request: bool = False,
    repo: str = "octo/app",
    **fields: Any,
) -> dict[str, Any]:
    kind = "pull" if pull_request else "issues"
    data = {
        "id": 5000 + number,
        "number": number,
        "title": f"Title {number}",
        "body": f"Body {number}",
        "state": "open",
        "html_url": f"https://github.com/{repo}/{kind}/{number}",
        "user": user(),
        "labels": [{"name": "bug"}],
        "assignees": [user("grace", 8)],
        "milestone": None,
        "created_at": "2026-01-01T09:00:00Z",
        "updated_at": updated_at,
    }
    if pull_request:
        data["draft"] = False
        data["pull_request"] = {"merged_at": None}
    data.update(fields)
    return data


def comment(
    comment_id: int,
    number: int,
    updated_at: str = "2026-02-01T11:00:00Z",
    *,
    on_pull_request: bool = False,
    repo: str = "octo/app",
    **fields: Any,
) -> dict[str, Any]:
    kind = "pull" if on_pull_request else "issues"
    data = {
        "id": comment_id,
        "body": f"Comment {comment_id}",
        "html_url": f"https://github.com/{repo}/{kind}/{number}#issuecomment-{comment_id}",
        "issue_url": f"{API}/repos/{repo}/issues/{number}",
        "user": user(),
        "created_at": "2026-02-01T11:00:00Z",
        "updated_at": updated_at,
    }
    data.update(fields)
    return data


def github(
    issues: list[dict[str, Any]] | None = None,
    comments: list[dict[str, Any]] | None = None,
    *,
    repo: str = "octo/app",
    repo_id: int = REPO_ID,
    **fields: Any,
) -> MockSource:
    """A GitHub holding one repository whose listings fit in a single page.

    ``fields`` override what the repository object says, such as ``private=True``.
    """
    source = MockSource()
    add_repository(source, issues or [], comments or [], repo=repo, repo_id=repo_id, **fields)
    return source


def add_repository(
    source: MockSource,
    issues: list[dict[str, Any]],
    comments: list[dict[str, Any]],
    *,
    repo: str = "octo/app",
    repo_id: int = REPO_ID,
    **fields: Any,
) -> None:
    source.add("GET", f"{API}/repos/{repo}", json=repository(repo, repo_id, **fields))
    source.add("GET", f"{API}/repos/{repo}/issues", json=issues)
    source.add("GET", f"{API}/repos/{repo}/issues/comments", json=comments)


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    """A connection that imports issues and comments only, like the connector once did."""
    return connect_all(source, documentation=False, releases=False, **config)


def connect_all(source: MockSource, **config: Any) -> ConnectorTester:
    """A connection with the settings the admin gets by default, unless overridden."""
    return ConnectorTester(
        GitHubConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def queries(source: MockSource, path: str) -> list[dict[str, str]]:
    """Query parameters of the requests sent to a path, in order."""
    return [dict(r.url.params) for r in source.requests if r.url.path == path]


def delivery(
    event: str,
    payload: dict[str, Any],
    *,
    delivery_id: str = "72d3162e-cc78-11e3-81ab-4c9367dc0958",
    secret: str = SECRETS["webhook_secret"],
) -> WebhookRequest:
    """A webhook request signed the way GitHub signs it."""
    return webhook_request(
        {"repository": repository(), **payload},
        headers={"X-GitHub-Event": event, "X-GitHub-Delivery": delivery_id},
        secret=secret,
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )


def sha_of(content: bytes) -> str:
    return hashlib.sha1(content).hexdigest()


def commit_sha(label: str) -> str:
    return hashlib.sha1(label.encode()).hexdigest()


def add_branch(
    source: MockSource, commit: str, branch: str = "main", *, repo: str = "octo/app"
) -> None:
    source.add("GET", f"{API}/repos/{repo}/branches/{branch}", json={"commit": {"sha": commit}})


def add_files(
    source: MockSource,
    commit: str,
    files: dict[str, bytes | str],
    *,
    repo: str = "octo/app",
    truncated: bool = False,
    rate_limited: tuple[str, ...] = (),
) -> None:
    """The tree of a commit and the blobs it points to, as the git API answers them.

    With ``truncated`` the recursive listing comes back cut short, so a client has to read
    the folders one by one. The files in ``rate_limited`` are answered with a rate limit.
    """
    entries = []
    for path, content in files.items():
        data = content.encode() if isinstance(content, str) else content
        sha = sha_of(data)
        entries.append(
            {"path": path, "mode": "100644", "type": "blob", "sha": sha, "size": len(data)}
        )
        if path in rate_limited:
            source.add(
                "GET",
                f"{API}/repos/{repo}/git/blobs/{sha}",
                status=403,
                json={"message": "API rate limit exceeded"},
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(time.time()) + 3600),
                },
            )
            continue
        source.add(
            "GET",
            f"{API}/repos/{repo}/git/blobs/{sha}",
            json={
                "sha": sha,
                "size": len(data),
                "encoding": "base64",
                "content": base64.b64encode(data).decode(),
            },
        )
    root = f"tree-{commit}"
    listing = {"sha": root, "truncated": truncated, "tree": entries[:1] if truncated else entries}
    source.add(
        "GET", f"{API}/repos/{repo}/git/trees/{commit}", params={"recursive": 1}, json=listing
    )
    if truncated:
        _add_folder(source, repo, root, entries, "")


def _add_folder(
    source: MockSource, repo: str, tree: str, entries: list[dict[str, Any]], prefix: str
) -> None:
    shown, folders = [], {}
    for entry in entries:
        name, _, rest = entry["path"][len(prefix) :].partition("/")
        if rest:
            folders.setdefault(name, []).append(entry)
        else:
            shown.append({**entry, "path": name})
    for name, inside in folders.items():
        sha = f"{tree}/{name}"
        shown.append({"path": name, "mode": "040000", "type": "tree", "sha": sha})
        _add_folder(source, repo, sha, inside, f"{prefix}{name}/")
    source.add("GET", f"{API}/repos/{repo}/git/trees/{tree}", json={"sha": tree, "tree": shown})


def change(path: str, content: bytes | str, status: str = "added", **fields: Any) -> dict[str, Any]:
    """A file of a comparison between two commits."""
    data = content.encode() if isinstance(content, str) else content
    return {"filename": path, "status": status, "sha": sha_of(data), **fields}


def add_compare(
    source: MockSource,
    base: str,
    head: str,
    changes: list[dict[str, Any]],
    *,
    status: str = "ahead",
    repo: str = "octo/app",
) -> None:
    source.add(
        "GET",
        f"{API}/repos/{repo}/compare/{base}...{head}",
        json={"status": status, "files": changes},
    )


def release(release_id: int, tag: str = "v1.0.0", **fields: Any) -> dict[str, Any]:
    data = {
        "id": release_id,
        "tag_name": tag,
        "name": f"Release {tag}",
        "body": f"Notes of {tag}",
        "draft": False,
        "prerelease": False,
        "html_url": f"https://github.com/octo/app/releases/tag/{tag}",
        "created_at": "2026-03-01T08:00:00Z",
        "published_at": "2026-03-01T09:00:00Z",
        "author": user(),
    }
    data.update(fields)
    return data


def add_releases(
    source: MockSource, releases: list[dict[str, Any]], *, repo: str = "octo/app"
) -> None:
    source.add("GET", f"{API}/repos/{repo}/releases", json=releases)


def repository_with_files(
    commit: str,
    files: dict[str, bytes | str],
    *,
    releases: list[dict[str, Any]] | None = None,
    issues: list[dict[str, Any]] | None = None,
    comments: list[dict[str, Any]] | None = None,
    branch: str = "main",
    truncated: bool = False,
    **fields: Any,
) -> MockSource:
    """A GitHub holding one repository with these files on its branch, and its releases."""
    source = github(issues=issues, comments=comments, **fields)
    add_branch(source, commit, branch)
    add_files(source, commit, files, truncated=truncated)
    add_releases(source, releases or [])
    return source


class Memory:
    """What Syna keeps of the events, deleting the way the engine does.

    A delete removes the item with that identifier (or every one starting with it, for a
    prefix delete), the items naming it as parent when no such item is stored, and
    everything below them through stored parents.
    """

    def __init__(self) -> None:
        self.items: dict[str, Item] = {}

    def apply(self, events: Iterable[Any]) -> "Memory":
        for event in events:
            if isinstance(event, ItemUpsert):
                self.items[event.item.external_id] = event.item
            elif isinstance(event, ItemDelete):
                self._delete(event.external_id, event.prefix)
        return self

    def _delete(self, external_id: str, prefix: bool) -> None:
        def named(value: str | None) -> bool:
            if value is None:
                return False
            return value.startswith(external_id) if prefix else value == external_id

        gone = {
            key
            for key, item in self.items.items()
            if named(key)
            or (named(item.parent_external_id) and item.parent_external_id not in self.items)
        }
        while below := {
            key
            for key, item in self.items.items()
            if key not in gone and item.parent_external_id in gone
        }:
            gone |= below
        for key in gone:
            del self.items[key]
