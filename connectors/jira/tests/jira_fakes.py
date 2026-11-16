"""Jira Cloud API objects and a mocked Jira, trimmed to the fields the connector reads."""

from typing import Any

from syna_connector_jira import JiraConnector
from syna_connector_sdk.testing import ConnectorTester, MockSource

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


def connect(source: MockSource, **config: Any) -> ConnectorTester:
    return ConnectorTester(
        JiraConnector(), source=source, config={**CONFIG, **config}, secrets=SECRETS
    )


def queries(source: MockSource, path: str) -> list[dict[str, str]]:
    """Query parameters of the requests sent to a path of the API, in order."""
    return [dict(r.url.params) for r in source.requests if r.url.path == f"/rest/api/3{path}"]
