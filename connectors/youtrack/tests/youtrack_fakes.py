"""YouTrack objects and a mocked YouTrack API, trimmed to the attributes the connector reads."""

import json
import re
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from syna_connector_sdk.testing import ConnectorTester, MockSource
from syna_connector_youtrack import YouTrackConnector

SITE = "https://example.youtrack.cloud"
API = f"{SITE}/api"
SECRETS = {"token": "perm:TEST1234567890"}
CONFIG = {"site_url": SITE, "projects": ["ABC"]}
ZONE = "Europe/Rome"


def ms(value: str) -> int:
    return int(datetime.fromisoformat(value).replace(tzinfo=UTC).timestamp() * 1000)


def user(name: str = "Ada Lovelace", user_id: str = "1-1") -> dict[str, Any]:
    return {"id": user_id, "login": name.split()[0].lower(), "fullName": name}


def project(short: str = "ABC", number: int = 1, **fields: Any) -> dict[str, Any]:
    return {
        "id": f"0-{number}",
        "shortName": short,
        "name": f"{short.title()} project",
        "description": None,
        "archived": False,
        **fields,
    }


def limited() -> dict[str, Any]:
    return {"$type": "LimitedVisibility", "permittedGroups": [{"id": "3-2"}], "permittedUsers": []}


def field(name: str, value: Any) -> dict[str, Any]:
    return {"name": name, "value": value}


def issue(
    number: int,
    updated: str = "2026-02-01T10:00:00",
    *,
    short: str = "ABC",
    **fields: Any,
) -> dict[str, Any]:
    data = {
        "id": f"2-{short.lower()}{number}",
        "idReadable": f"{short}-{number}",
        "summary": f"Summary {number}",
        "description": f"Description {number}",
        "created": ms("2026-01-01T09:00:00"),
        "updated": ms(updated),
        "resolved": None,
        "reporter": user(),
        "project": {"id": "0-1", "shortName": short},
        "tags": [{"name": "backend"}],
        "customFields": [
            field("State", {"name": "In Progress"}),
            field("Type", {"name": "Bug"}),
            field("Priority", {"name": "Major"}),
            field("Assignee", user("Grace Hopper", "1-2")),
        ],
        "visibility": {"$type": "UnlimitedVisibility"},
    }
    data.update(fields)
    return data


def comment(number: int, **fields: Any) -> dict[str, Any]:
    data = {
        "id": f"4-{number}",
        "text": f"Comment {number}",
        "created": ms("2026-02-01T11:00:00"),
        "updated": None,
        "deleted": False,
        "author": user("Grace Hopper", "1-2"),
        "visibility": {"$type": "UnlimitedVisibility"},
    }
    data.update(fields)
    return data


def youtrack(
    issues: list[dict[str, Any]] | None = None,
    comments: dict[str, list[dict[str, Any]]] | None = None,
    projects: list[dict[str, Any]] | None = None,
    *,
    zone: str | None = ZONE,
) -> MockSource:
    """A YouTrack that applies the queries the connector sends, like the real one.

    Searches filter by project and by ``updated``, read the time in the time zone of the
    account, come oldest first and are cut with ``$top`` and ``$skip``. ``comments`` maps
    the database id of an issue to its comments.
    """
    known = projects if projects is not None else [project()]
    source = MockSource()

    def cut(rows: list[Any], request: httpx.Request) -> list[Any]:
        skip = int(request.url.params.get("$skip", 0))
        return rows[skip : skip + int(request.url.params.get("$top", 42))]

    def matching(query: str) -> list[dict[str, Any]] | None:
        short = re.search(r"project: \{(\w+)\}", query).group(1)
        if short not in {p["shortName"] for p in known}:
            return None
        bound = 0
        if found := re.search(r"updated: (\S+) \.\. \*", query):
            local = datetime.fromisoformat(found.group(1))
            bound = local.replace(tzinfo=ZoneInfo(zone or "UTC")).timestamp() * 1000
        return sorted(
            (
                i
                for i in issues or []
                if i["project"]["shortName"] == short and i["updated"] >= bound
            ),
            key=lambda i: i["updated"],
        )

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        if path == "/users/me":
            general = {"timezone": {"id": zone} if zone else None}
            return httpx.Response(
                200,
                json={
                    "login": "ada",
                    "fullName": "Ada Lovelace",
                    "guest": False,
                    "profiles": {"general": general},
                },
            )
        if path == "/admin/projects":
            return httpx.Response(200, json=cut(known, request))
        if path == "/issuesGetter/count":
            found = matching(json.loads(request.content)["query"])
            return httpx.Response(200, json={"count": len(found or [])})
        if path == "/issues":
            found = matching(request.url.params["query"])
            if found is None:
                return httpx.Response(400, json={"error": "invalid_query"})
            return httpx.Response(200, json=cut(found, request))
        issue_id = re.fullmatch(r"/issues/([^/]+)/comments", path).group(1)
        return httpx.Response(200, json=cut((comments or {}).get(issue_id, []), request))

    for path in ("/users/me", "/admin/projects", "/issues"):
        source.add("GET", API + path, handler=answer)
    source.add("POST", API + "/issuesGetter/count", handler=answer)
    for data in issues or []:
        source.add("GET", f"{API}/issues/{data['id']}/comments", handler=answer)
    return source


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        YouTrackConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def searches(source: MockSource) -> list[httpx.QueryParams]:
    return [r.url.params for r in source.requests if r.url.path == "/api/issues"]
