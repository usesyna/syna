"""Jira Cloud API objects and a mocked Jira, trimmed to the fields the connector reads."""

from typing import Any

from syna_connector_jira import JiraConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

SITE = "https://acme.atlassian.net"
API = f"{SITE}/rest/api/3"
SECRETS = {
    "email": "ada@acme.example",
    "api_token": "ATATT3xFfGF0TEST1234567890",
    "webhook_secret": "hook-s3cret-value",
}
CONFIG = {"site_url": SITE, "projects": ["DOCS"]}


def myself(name: str = "Ada Lovelace", time_zone: str = "UTC") -> dict[str, Any]:
    return {"accountId": "557058:ada", "displayName": name, "timeZone": time_zone}


def project(key: str = "DOCS", project_id: str = "10000", name: str = "Documentation"):
    return {"id": project_id, "key": key, "name": name}


def permissions(granted: bool = True) -> dict[str, Any]:
    return {"permissions": {"BROWSE_PROJECTS": {"havePermission": granted}}}


SPRINT_FIELD = "customfield_10020"
FIELDS = [
    {"id": "summary", "name": "Summary", "schema": {"type": "string", "system": "summary"}},
    {
        "id": SPRINT_FIELD,
        "name": "Sprint",
        "schema": {"type": "array", "custom": "com.pyxis.greenhopper.jira:gh-sprint"},
    },
]


def user(name: str = "Ada Lovelace", account_id: str = "557058:ada") -> dict[str, Any]:
    return {"accountId": account_id, "displayName": name}


def adf(text: str) -> dict[str, Any]:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def comment(
    comment_id: int, updated: str = "2026-02-01T11:00:00.000+0000", **fields: Any
) -> dict[str, Any]:
    data = {
        "id": str(comment_id),
        "author": user("Grace Hopper", "557058:grace"),
        "body": adf(f"Comment {comment_id}"),
        "created": "2026-02-01T11:00:00.000+0000",
        "updated": updated,
    }
    data.update(fields)
    return data


def issue(
    number: int,
    updated: str = "2026-02-01T10:00:00.000+0000",
    *,
    key: str = "DOCS",
    comments: list[dict[str, Any]] | None = None,
    total: int | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """An issue as the search returns it, comments included."""
    comments = comments or []
    data = {
        "summary": f"Summary {number}",
        "description": adf(f"Description {number}"),
        "status": {"name": "In Progress", "statusCategory": {"name": "In Progress"}},
        "issuetype": {"name": "Task"},
        "priority": {"name": "High"},
        "assignee": user("Grace Hopper", "557058:grace"),
        "reporter": user(),
        "labels": ["backend"],
        "parent": None,
        "project": project(key),
        "security": None,
        "created": "2026-01-01T09:00:00.000+0000",
        "updated": updated,
        SPRINT_FIELD: None,
        "comment": {
            "comments": comments,
            "startAt": 0,
            "maxResults": len(comments),
            "total": len(comments) if total is None else total,
        },
    }
    data.update(fields)
    return {"id": str(20000 + number), "key": f"{key}-{number}", "fields": data}


def page(issues: list[dict[str, Any]], token: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"issues": issues, "isLast": token is None}
    if token:
        body["nextPageToken"] = token
    return body


def jira(
    issues: list[dict[str, Any]] | None = None, *, time_zone: str = "UTC", **projects: str
) -> MockSource:
    """A Jira site holding some projects (DOCS by default).

    Every search answers ``issues`` when given; otherwise the test registers the searches.
    """
    source = MockSource()
    source.add("GET", f"{API}/myself", json=myself(time_zone=time_zone))
    source.add("GET", f"{API}/field", json=FIELDS)
    for key, project_id in (projects or {"DOCS": "10000"}).items():
        source.add("GET", f"{API}/project/{key}", json=project(key, project_id))
    if issues is not None:
        source.add("GET", f"{API}/search/jql", json=page(issues))
    return source


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        JiraConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def queries(source: MockSource, path: str) -> list[dict[str, str]]:
    """Query parameters of the requests sent to a path of the API, in order."""
    return [dict(r.url.params) for r in source.requests if r.url.path == f"/rest/api/3{path}"]


def event_payload(
    event: str, number: int = 1, *, key: str = "DOCS", **extra: Any
) -> dict[str, Any]:
    """A webhook payload. Rich text in it is wiki markup, which the connector never reads."""
    payload: dict[str, Any] = {
        "timestamp": 1772323200000,
        "webhookEvent": event,
        "user": user(),
        "issue": {
            "id": str(20000 + number),
            "key": f"{key}-{number}",
            "fields": {"project": project(key), "description": "h1. Wiki *markup*"},
        },
    }
    payload.update(extra)
    return payload


def delivery(
    payload: dict[str, Any],
    *,
    delivery_id: str = "0e5a5d4c-8d1b-4c39-9f3a-2f1c0b7a4e11",
    secret: str = SECRETS["webhook_secret"],
) -> WebhookRequest:
    """A webhook request signed the way Jira signs it."""
    return webhook_request(
        payload,
        headers={"X-Atlassian-Webhook-Identifier": delivery_id},
        secret=secret,
        signature_header="X-Hub-Signature",
        signature_prefix="sha256=",
    )
