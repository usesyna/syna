"""Connections of the sample company, fed through the real connector paths.

* A generic webhook connection receives signed helpdesk events, each one a
  delivery written by the engine like any webhook.
* A GitHub connection runs one pull inline against a fake GitHub served by an
  ``httpx.MockTransport``: nothing leaves the machine. It is paused afterwards,
  so the worker never calls the real service with its made-up token.
"""

import json
import secrets
import uuid
import zlib
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select
from syna_connector_sdk import WebhookRequest, hmac_sha256

from syna.connections import engine
from syna.connections import service as connections
from syna.connections.errors import Sentence
from syna.connections.models import Connection, ConnectionScope, RunTrigger
from syna.memory.models import MemoryItem
from syna.sample.content import OWNER, SampleContext

SAMPLE_PAUSE_MESSAGE = (
    "Sample connection: it imported example data once and stays paused, "
    "so it never contacts a real service."
)

_SIGNATURE_HEADER = "X-Syna-Signature"
_DELIVERY_HEADER = "X-Syna-Delivery"


async def _keys(context: SampleContext, connection_id: uuid.UUID, keys: dict[str, str]) -> None:
    """Record the memory items a connection imported under the keys of the data."""
    rows = await context.session.execute(
        select(MemoryItem.external_id, MemoryItem.id).where(
            MemoryItem.connection_id == connection_id,
            MemoryItem.external_id.in_(keys),
        )
    )
    found = dict(rows.all())
    for external_id, key in keys.items():
        context.items[key] = found[external_id]


# --- Helpdesk tickets through the generic webhook connector -----------------


async def import_helpdesk(context: SampleContext) -> None:
    spec = context.data["sources"]["helpdesk"]
    session, principal = context.session, context.principal(spec.get("by", OWNER))
    secret = secrets.token_urlsafe(32)
    created = await connections.create_connection(
        session,
        principal,
        context.workspace.id,
        connector_key="webhook",
        name=spec["name"],
        scope=ConnectionScope.SHARED,
        project_id=context.projects[spec["project"]],
        config={
            "mapping": {
                "title": "ticket.subject",
                "body": "ticket.description",
                "external_id": "ticket.id",
                "url": "ticket.url",
                "occurred_at": "ticket.updated_at",
                "metadata": "ticket.details",
            }
        },
        secrets={"secret": secret},
    )
    connection = await connections.activate(session, principal, created.id)
    await session.commit()
    keys = {}
    for ticket in spec["tickets"]:
        payload = {
            "event": "ticket.updated",
            "ticket": {
                "id": ticket["id"],
                "subject": ticket["subject"],
                "description": ticket["description"],
                "url": f"{spec['host']}/tickets/{ticket['id']}",
                "updated_at": context.when(ticket["days_ago"], ticket.get("at")).isoformat(),
                "details": ticket["details"],
            },
        }
        body = json.dumps(payload, ensure_ascii=False).encode()
        request = WebhookRequest(
            body=body,
            headers={
                _SIGNATURE_HEADER: hmac_sha256(secret, body),
                _DELIVERY_HEADER: f"helpdesk-{ticket['id']}-{ticket['days_ago']}",
            },
        )
        received = await engine.receive_webhook(session, connection, request)
        await session.commit()
        if received.delivery is not None:
            await engine.apply_delivery(received.delivery)
        keys[str(ticket["id"])] = ticket["key"]
    await _keys(context, connection.id, keys)


# --- A repository through the GitHub connector and a fake GitHub ------------


def _account(login: str) -> dict[str, Any]:
    return {"login": login, "id": zlib.crc32(login.encode()) % 10_000_000}


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    """Answers the few GitHub API calls a sync makes, from the sample data."""

    def __init__(self, context: SampleContext, spec: dict[str, Any]) -> None:
        self.repository = {
            "id": spec["repository_id"],
            "full_name": spec["repository"],
            "html_url": f"{spec['host']}/{spec['repository']}",
        }
        self.issues: list[dict[str, Any]] = []
        self.comments: list[dict[str, Any]] = []
        web = self.repository["html_url"]
        api = f"{spec['host']}/api/v3/repos/{spec['repository']}"
        for entry in spec["items"]:
            pull_request = entry["kind"] == "pull_request"
            path = "pull" if pull_request else "issues"
            created = context.when(entry["days_ago"], entry.get("at"))
            updated = context.when(entry.get("updated_days_ago", entry["days_ago"]))
            issue: dict[str, Any] = {
                "id": entry["number"] * 1000 + 7,
                "number": entry["number"],
                "title": entry["title"],
                "body": entry.get("body", ""),
                "html_url": f"{web}/{path}/{entry['number']}",
                "user": _account(entry["author"]),
                "labels": [{"name": label} for label in entry.get("labels", [])],
                "assignees": [_account(login) for login in entry.get("assignees", [])],
                "state": entry.get("state", "open"),
                "created_at": _iso(created),
                "updated_at": _iso(updated),
            }
            if pull_request:
                issue["pull_request"] = {
                    "merged_at": _iso(updated) if entry.get("merged") else None
                }
            self.issues.append(issue)
            for comment in entry.get("comments", []):
                moment = _iso(context.when(comment["days_ago"], comment.get("at")))
                self.comments.append(
                    {
                        "id": comment["id"],
                        "body": comment["body"],
                        "html_url": f"{web}/{path}/{entry['number']}#issuecomment-{comment['id']}",
                        "issue_url": f"{api}/issues/{entry['number']}",
                        "user": _account(comment["author"]),
                        "created_at": moment,
                        "updated_at": moment,
                    }
                )
        self.issues.sort(key=lambda record: record["updated_at"])
        self.comments.sort(key=lambda record: record["updated_at"])
        self.prefix = f"/api/v3/repos/{spec['repository']}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v3/user":
            return httpx.Response(200, json={"login": "dispatch-sync"})
        if path == self.prefix:
            return httpx.Response(200, json=self.repository)
        if path == f"{self.prefix}/issues":
            limit = int(request.url.params.get("per_page", 100))
            return httpx.Response(200, json=self.issues[:limit])
        if path == f"{self.prefix}/issues/comments":
            limit = int(request.url.params.get("per_page", 100))
            return httpx.Response(200, json=self.comments[:limit])
        return httpx.Response(404, json={"message": "Not Found"})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


async def import_github(context: SampleContext) -> None:
    spec = context.data["sources"]["github"]
    session, principal = context.session, context.principal(spec.get("by", OWNER))
    fake = FakeGitHub(context, spec)
    created = await connections.create_connection(
        session,
        principal,
        context.workspace.id,
        connector_key="github",
        name=spec["name"],
        scope=ConnectionScope.SHARED,
        project_id=context.projects[spec["project"]],
        # Issues and pull requests: the fake GitHub serves no files and no releases.
        config={
            "repositories": [spec["repository"]],
            "api_url": f"{spec['host']}/api/v3",
            "documentation": False,
            "releases": False,
        },
        secrets={"access_token": f"sample-{secrets.token_hex(16)}"},
    )
    # Nothing is queued or due: no worker syncs it against the real service.
    await connections.activate(
        session, principal, created.id, transport=fake.transport(), schedule=False
    )
    await session.commit()
    await engine.run_sync(
        created.id, trigger=RunTrigger.ACTIVATE, force=True, transport=fake.transport()
    )
    connection = await session.get_one(Connection, created.id, populate_existing=True)
    await engine.pause(
        session,
        connection,
        Sentence("connection.state.sample", SAMPLE_PAUSE_MESSAGE),
        reason="sample",
    )
    await session.commit()
    keys = {}
    for entry in spec["items"]:
        keys[f"{spec['repository_id']}#{entry['number']}"] = entry["key"]
        for comment in entry.get("comments", []):
            if "key" in comment:
                keys[f"{spec['repository_id']}#comment-{comment['id']}"] = comment["key"]
    await _keys(context, connection.id, keys)
