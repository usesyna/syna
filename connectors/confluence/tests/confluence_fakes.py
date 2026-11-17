"""Confluence Cloud API objects and a mocked Confluence, trimmed to what the connector reads."""

import json
from typing import Any
from urllib.parse import urlencode

import httpx
from syna_connector_confluence import ConfluenceConnector
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, MockSource, webhook_request

SITE = "https://acme.atlassian.net"
API = f"{SITE}/wiki/rest/api"
V2 = f"{SITE}/wiki/api/v2"
SEARCH = f"{API}/content/search"
SECRETS = {
    "email": "ada@acme.example",
    "api_token": "ATATT3xFfGF0TEST1234567890",
    "webhook_secret": "hook-s3cret-value",
}
CONFIG = {"site_url": SITE, "spaces": ["DOCS"]}


def user(name: str = "Ada Lovelace", account_id: str = "557058:ada") -> dict[str, Any]:
    return {"accountId": account_id, "displayName": name}


def me(name: str = "Ada Lovelace", time_zone: str = "UTC") -> dict[str, Any]:
    return {**user(name), "timeZone": time_zone}


def no_restrictions() -> dict[str, Any]:
    return {"user": {"results": [], "size": 0}, "group": {"results": [], "size": 0}}


def restrictions(*, users: int = 0, groups: int = 0) -> dict[str, Any]:
    return {
        "user": {"results": [user()] * users, "size": users},
        "group": {"results": [{"name": "staff"}] * groups, "size": groups},
    }


def page_id(number: int) -> str:
    return str(30000 + number)


def page(
    number: int,
    when: str = "2026-02-01T10:00:00.000Z",
    *,
    space: str = "DOCS",
    kind: str = "page",
    body: str | None = None,
    ancestors: list[dict[str, Any]] | None = None,
    labels: tuple[str, ...] = ("runbook",),
    read: dict[str, Any] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """A page as the search returns it, expanded like the connector asks."""
    identifier = page_id(number)
    data = {
        "id": identifier,
        "type": kind,
        "status": "current",
        "title": f"Page {number}",
        "space": {"key": space, "name": "Documentation"},
        "history": {"createdBy": user(), "createdDate": "2026-01-01T09:00:00.000Z"},
        "version": {"by": user("Grace Hopper", "557058:grace"), "when": when, "number": 3},
        "ancestors": ancestors or [],
        "body": {
            "storage": {
                "value": f"<p>Body {number}</p>" if body is None else body,
                "representation": "storage",
            }
        },
        "metadata": {"labels": {"results": [{"name": name} for name in labels]}},
        "restrictions": {"read": {"restrictions": read or no_restrictions()}},
        "_links": {"webui": f"/spaces/{space}/pages/{identifier}/Page+{number}"},
    }
    data.update(fields)
    return data


def space(key: str = "DOCS", space_id: str = "100", name: str = "Documentation", **fields: Any):
    return {
        "id": space_id,
        "key": key,
        "name": name,
        "type": "global",
        "status": "current",
        "_links": {"webui": f"/spaces/{key}"},
        **fields,
    }


def ancestor(number: int, kind: str = "page") -> dict[str, Any]:
    return {"id": page_id(number), "type": kind, "title": f"Page {number}"}


def comment(
    number: int,
    on: int = 1,
    when: str = "2026-02-01T11:00:00.000Z",
    *,
    body: str | None = None,
    container_kind: str = "page",
    **fields: Any,
) -> dict[str, Any]:
    data = {
        "id": str(40000 + number),
        "type": "comment",
        "status": "current",
        "container": {"id": page_id(on), "type": container_kind, "title": f"Page {on}"},
        "history": {
            "createdBy": user("Grace Hopper", "557058:grace"),
            "createdDate": "2026-02-01T11:00:00.000Z",
        },
        "version": {"when": when, "number": 1},
        "body": {"storage": {"value": f"<p>Comment {number}</p>" if body is None else body}},
        "extensions": {"location": "footer"},
        "ancestors": [],
    }
    data.update(fields)
    return data


def confluence(
    pages: list[dict[str, Any]] | list[list[dict[str, Any]]] | None = None,
    comments: list[dict[str, Any]] | list[list[dict[str, Any]]] | None = None,
    *,
    time_zone: str = "UTC",
    unrestricted: bool = True,
    trashed: list[int] | None = None,
) -> MockSource:
    """A site whose searches answer ``pages`` and ``comments``.

    Each argument is a list of results, or a list of such lists when the answer spans
    several pages. Every page that a result mentions can be read by id, and every ancestor
    has no restriction unless ``unrestricted`` is turned off. The spaces DOCS, OPS and
    WEB exist, with the pages numbered in ``trashed`` in their trash.
    """
    source = MockSource()
    source.add("GET", f"{API}/user/current", json=me(time_zone=time_zone))
    space_ids = {"DOCS": "100", "OPS": "101", "WEB": "102"}

    def spaces(request: httpx.Request) -> httpx.Response:
        keys = request.url.params["keys"].split(",")
        known = [space(key, space_ids[key]) for key in keys if key in space_ids]
        return httpx.Response(200, json={"results": known})

    source.add("GET", f"{V2}/spaces", handler=spaces)
    for space_id in space_ids.values():
        source.add(
            "GET",
            f"{V2}/spaces/{space_id}/pages",
            params={"status": "trashed"},
            json={"results": [{"id": page_id(n)} for n in trashed or []]},
        )
        source.add(
            "GET",
            f"{V2}/spaces/{space_id}/blogposts",
            params={"status": "trashed"},
            json={"results": []},
        )
    batches = {"pages": _batches(pages), "comments": _batches(comments)}

    def search(request: httpx.Request) -> httpx.Response:
        query = request.url.params
        key = "comments" if "type = comment" in query["cql"] else "pages"
        index = int(query.get("cursor", 0))
        listed = batches[key]
        body: dict[str, Any] = {
            "results": listed[index] if listed else [],
            "_links": {"base": f"{SITE}/wiki"},
        }
        if index + 1 < len(listed):
            following = urlencode({"cql": query["cql"], "cursor": index + 1})
            body["_links"]["next"] = f"/rest/api/content/search?{following}"
        return httpx.Response(200, json=body)

    source.add("GET", SEARCH, handler=search)
    seen = {}
    for batch in batches["pages"]:
        for data in batch:
            seen[data["id"]] = data
            if unrestricted:
                for parent in data["ancestors"]:
                    source.add(
                        "GET",
                        f"{API}/content/{parent['id']}/restriction/byOperation/read",
                        json={"operation": "read", "restrictions": no_restrictions()},
                    )
    for identifier, data in seen.items():
        source.add("GET", f"{API}/content/{identifier}", json=data)
    return source


def _batches(results: list[Any] | None) -> list[list[dict[str, Any]]]:
    if not results:
        return []
    return results if isinstance(results[0], list) else [results]


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        ConfluenceConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def cqls(source: MockSource) -> list[str]:
    """The CQL of every search sent, in order."""
    return [r.url.params["cql"] for r in source.requests if r.url.path.endswith("/content/search")]


def event_payload(
    event: str, number: int = 1, *, space: str = "DOCS", **extra: Any
) -> dict[str, Any]:
    prefix = event.split("_")[0]
    payload: dict[str, Any] = {
        "event": event,
        "timestamp": 1772323200000,
        "userAccountId": "557058:ada",
        prefix: {"id": int(page_id(number)), "spaceKey": space, "title": f"Page {number}"},
    }
    payload.update(extra)
    return payload


def delivery(
    payload: dict[str, Any],
    *,
    delivery_id: str = "0e5a5d4c-8d1b-4c39-9f3a-2f1c0b7a4e11",
    secret: str = SECRETS["webhook_secret"],
) -> WebhookRequest:
    """A webhook request signed the way a relay signs it."""
    return webhook_request(
        payload,
        headers={"X-Atlassian-Webhook-Identifier": delivery_id},
        secret=secret,
        signature_header="X-Hub-Signature",
        signature_prefix="sha256=",
    )


def body_of(request: httpx.Request) -> Any:
    return json.loads(request.content)
