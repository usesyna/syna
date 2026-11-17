"""Linear objects and a mocked Linear API, trimmed to the fields the connector reads."""

import json
import re
import time
from typing import Any

import httpx
from syna_connector_linear import LinearConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

URL = "https://api.linear.app/graphql"
SECRETS = {"api_key": "lin_api_TEST1234567890", "webhook_secret": "lin_wh_TESTsecret"}
CONFIG = {"teams": ["ENG"]}


def user(name: str = "Ada Lovelace", user_id: str = "user-ada") -> dict[str, Any]:
    return {"id": user_id, "name": name, "displayName": name.split()[0].lower()}


def team(
    key: str = "ENG", visibility: str = "public", *, name: str | None = None, **fields: Any
) -> dict[str, Any]:
    return {
        "id": f"team-{key.lower()}",
        "key": key,
        "name": name or f"{key.title()} team",
        "description": None,
        "visibility": visibility,
        "issueCount": 12,
        **fields,
    }


def issue(
    number: int,
    updated: str = "2026-02-01T10:00:00.000Z",
    *,
    key: str = "ENG",
    visibility: str = "public",
    **fields: Any,
) -> dict[str, Any]:
    data = {
        "id": f"issue-{key.lower()}-{number}",
        "identifier": f"{key}-{number}",
        "title": f"Title {number}",
        "description": f"Description {number}",
        "priority": 2,
        "priorityLabel": "High",
        "url": f"https://linear.app/acme/issue/{key}-{number}/title-{number}",
        "createdAt": "2026-01-01T09:00:00.000Z",
        "updatedAt": updated,
        "archivedAt": None,
        "trashed": None,
        "dueDate": None,
        "estimate": None,
        "creator": user(),
        "botActor": None,
        "assignee": user("Grace Hopper", "user-grace"),
        "state": {"name": "In Progress", "type": "started"},
        "team": team(key, visibility),
        "project": None,
        "cycle": None,
        "parent": None,
        "labels": {"nodes": [{"name": "backend"}]},
    }
    data.update(fields)
    return data


def comment(
    number: int,
    on: int = 1,
    updated: str = "2026-02-01T11:00:00.000Z",
    *,
    key: str = "ENG",
    visibility: str = "public",
    **fields: Any,
) -> dict[str, Any]:
    data = {
        "id": f"comment-{number}",
        "body": f"Comment {number}",
        "url": f"https://linear.app/acme/issue/{key}-{on}/title-{on}#comment-{number}",
        "createdAt": "2026-02-01T11:00:00.000Z",
        "updatedAt": updated,
        "archivedAt": None,
        "resolvedAt": None,
        "quotedText": None,
        "user": user("Grace Hopper", "user-grace"),
        "botActor": None,
        "externalUser": None,
        "parent": None,
        "issue": {
            "id": f"issue-{key.lower()}-{on}",
            "identifier": f"{key}-{on}",
            "archivedAt": None,
            "trashed": None,
            "team": {"key": key, "visibility": visibility},
        },
    }
    data.update(fields)
    return data


def _newer_or_equal(node: dict[str, Any], bound: str | None) -> bool:
    return bound is None or node["updatedAt"] >= bound


def linear(
    issues: list[dict[str, Any]] | None = None,
    comments: list[dict[str, Any]] | None = None,
    teams: list[dict[str, Any]] | None = None,
    *,
    page_size: int = 50,
) -> MockSource:
    """A Linear that applies the filters the connector sends, like the real one.

    Lists are filtered by team and by ``updatedAt``, hide archived and trashed objects unless
    ``includeArchived`` is set, come newest first, and are cut into pages of ``page_size``
    whose cursors read ``o<offset>``.
    """
    known = teams if teams is not None else [team("ENG"), team("OPS", "private")]
    source = MockSource()

    def paged(nodes: list[dict[str, Any]], variables: dict[str, Any]) -> dict[str, Any]:
        start = int((variables.get("after") or "o0")[1:])
        end = start + page_size
        return {
            "nodes": nodes[start:end],
            "pageInfo": {"hasNextPage": end < len(nodes), "endCursor": f"o{end}"},
        }

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        query, variables = body["query"], body["variables"]
        operation = re.search(r"(query|mutation)\s*(\w*)", query).group(2)
        filter_ = variables.get("filter") or {}
        if operation == "Teams":
            keys = (filter_.get("key") or {}).get("in")
            chosen = [t for t in known if keys is None or t["key"] in keys]
            data = {
                "viewer": {
                    "name": "Ada Lovelace",
                    "organization": {"name": "Acme", "urlKey": "acme"},
                },
                "teams": paged(chosen, variables),
            }
        elif operation in ("Issues", "IssueIds"):
            wanted = filter_["team"]["key"]["eq"]
            bound = (filter_.get("updatedAt") or {}).get("gte")
            archived = variables.get("archived", True)
            chosen = sorted(
                (
                    n
                    for n in issues or []
                    if n["team"]["key"] == wanted
                    and _newer_or_equal(n, bound)
                    and (archived or not (n["archivedAt"] or n["trashed"]))
                ),
                key=lambda n: n["updatedAt"],
                reverse=True,
            )
            data = {"issues": paged(chosen, variables)}
        elif operation == "Comments":
            wanted = filter_["issue"]["team"]["key"]["eq"]
            bound = (filter_.get("updatedAt") or {}).get("gte")
            archived = variables.get("archived", True)
            chosen = sorted(
                (
                    n
                    for n in comments or []
                    if (n["issue"] or {}).get("team", {}).get("key") == wanted
                    and _newer_or_equal(n, bound)
                    and (archived or not n["archivedAt"])
                ),
                key=lambda n: n["updatedAt"],
                reverse=True,
            )
            data = {"comments": paged(chosen, variables)}
        elif operation == "Issue":
            found = next((n for n in issues or [] if n["id"] == variables["id"]), None)
            return _entity("issue", found)
        elif operation == "Comment":
            found = next((n for n in comments or [] if n["id"] == variables["id"]), None)
            return _entity("comment", found)
        else:
            raise AssertionError(f"Unexpected query: {query}")
        return httpx.Response(200, json={"data": data})

    source.add("POST", URL, handler=answer)
    return source


def _entity(name: str, found: dict[str, Any] | None) -> httpx.Response:
    if found is None:
        error = {
            "message": "Entity not found: " + name.title(),
            "extensions": {"type": "invalid input"},
        }
        return httpx.Response(200, json={"errors": [error], "data": None})
    return httpx.Response(200, json={"data": {name: found}})


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        LinearConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def operations(source: MockSource, name: str) -> list[dict[str, Any]]:
    """Variables of every query of an operation sent to the mocked Linear, in order."""
    sent = (json.loads(r.content) for r in source.requests)
    return [
        body["variables"]
        for body in sent
        if re.search(r"(?:query|mutation)\s*(\w*)", body["query"]).group(1) == name
    ]


def payload(
    kind: str, action: str, data: dict[str, Any], *, stamp: int | None = None, **extra: Any
) -> dict[str, Any]:
    body = {
        "action": action,
        "type": kind,
        "data": data,
        "url": "https://linear.app/acme/issue/ENG-1",
        "createdAt": "2026-03-01T10:00:00.000Z",
        "organizationId": "org-1",
        "webhookId": "hook-1",
        "webhookTimestamp": int(time.time() * 1000) if stamp is None else stamp,
    }
    body.update(extra)
    return body


def delivery(
    body: dict[str, Any],
    *,
    delivery_id: str = "8a1f64f0-3c35-4d6c-9c84-5c0e9d8f3a10",
    secret: str = SECRETS["webhook_secret"],
) -> WebhookRequest:
    """A webhook request signed the way Linear signs it: a bare hex HMAC of the body."""
    return webhook_request(
        body,
        headers={"Linear-Delivery": delivery_id, "Linear-Event": body["type"]},
        secret=secret,
        signature_header="Linear-Signature",
    )
