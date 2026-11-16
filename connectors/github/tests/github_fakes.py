"""GitHub API objects and a mocked GitHub, trimmed to the fields the connector reads."""

from typing import Any

from syna_connector_github import GitHubConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

API = "https://api.github.com"
REPO_ID = 1296269
SECRETS = {"access_token": "github_pat_TEST1234567890", "webhook_secret": "hook-s3cret-value"}
CONFIG = {"repositories": ["octo/app"]}


def user(login: str = "ada", user_id: int = 7) -> dict[str, Any]:
    return {"login": login, "id": user_id}


def repository(full_name: str = "octo/app", repo_id: int = REPO_ID) -> dict[str, Any]:
    return {
        "id": repo_id,
        "full_name": full_name,
        "description": f"About {full_name}",
        "html_url": f"https://github.com/{full_name}",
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
) -> MockSource:
    """A GitHub holding one repository whose listings fit in a single page."""
    source = MockSource()
    add_repository(source, issues or [], comments or [], repo=repo, repo_id=repo_id)
    return source


def add_repository(
    source: MockSource,
    issues: list[dict[str, Any]],
    comments: list[dict[str, Any]],
    *,
    repo: str = "octo/app",
    repo_id: int = REPO_ID,
) -> None:
    source.add("GET", f"{API}/repos/{repo}", json=repository(repo, repo_id))
    source.add("GET", f"{API}/repos/{repo}/issues", json=issues)
    source.add("GET", f"{API}/repos/{repo}/issues/comments", json=comments)


def connect(source: MockSource, **config: Any) -> ConnectorTester:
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
