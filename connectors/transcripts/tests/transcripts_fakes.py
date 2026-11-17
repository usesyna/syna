"""Fake Fathom and Fireflies services and signed webhook requests."""

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from syna_connector_sdk import WebhookRequest, hmac_sha256
from syna_connector_sdk.testing import ConnectorTester, MockSource
from syna_connector_transcripts import TranscriptsConnector

NOW = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
FATHOM = "https://api.fathom.ai/external/v1/meetings"
FIREFLIES = "https://api.fireflies.ai/graphql"

FATHOM_KEY = b"0123456789abcdef0123456789abcdef"
FATHOM_SECRET = "whsec_" + base64.b64encode(FATHOM_KEY).decode()
FIREFLIES_SECRET = "ff-signing-secret"
GENERIC_SECRET = "a-long-shared-secret-1234"

FATHOM_CONFIG = {"provider": "fathom", "start_date": "2026-01-01"}
FIREFLIES_CONFIG = {"provider": "fireflies", "start_date": "2026-01-01"}
GENERIC_CONFIG = {"provider": "generic"}
FATHOM_SECRETS = {"api_key": "fathom-key-123456", "webhook_secret": FATHOM_SECRET}
FIREFLIES_SECRETS = {"api_key": "ff-key-123456", "webhook_secret": FIREFLIES_SECRET}
GENERIC_SECRETS = {"webhook_secret": GENERIC_SECRET}


def connect_with(
    source: MockSource | None, config: dict, secrets: dict, **more: Any
) -> ConnectorTester:
    return ConnectorTester(
        TranscriptsConnector(), source=source, config={**config, **more}, secrets=secrets
    )


def fathom_meeting(number: int, created: str = "2026-03-05T16:00:00Z", **fields: Any) -> dict:
    data = {
        "title": f"Meeting {number}",
        "meeting_title": f"Calendar {number}",
        "recording_id": 1000 + number,
        "url": f"https://fathom.video/calls/{1000 + number}",
        "share_url": f"https://fathom.video/share/abc{number}",
        "created_at": created,
        "scheduled_start_time": created,
        "recording_start_time": created,
        "recording_end_time": created.replace("T16:00", "T16:45"),
        "recorded_by": {"name": "Alice Johnson", "email": "alice@acme.example"},
        "calendar_invitees": [
            {"name": "Alice Johnson", "email": "alice@acme.example"},
            {"name": "", "email": "bob@partner.example"},
        ],
        "transcript": [
            {
                "speaker": {"display_name": "Alice Johnson"},
                "text": "Let's revisit the budget.",
                "timestamp": "00:00:05",
            },
            {
                "speaker": {"display_name": "Alice Johnson"},
                "text": "Starting with Q1.",
                "timestamp": "00:00:09",
            },
            {
                "speaker": {"display_name": "Bob"},
                "text": "Sounds good.",
                "timestamp": "01:02:03",
            },
        ],
        "default_summary": {
            "template_name": "general",
            "markdown_formatted": "## Summary\nBudget.",
        },
        "action_items": [
            {
                "description": "Email revised proposal",
                "completed": False,
                "assignee": {"name": "Alice Johnson"},
            },
            {"description": "Book the room", "completed": True, "assignee": None},
        ],
    }
    data.update(fields)
    return data


class Fathom:
    """A Fathom account holding meetings, served ``page_size`` at a time."""

    def __init__(self, meetings: list[dict] | None = None, page_size: int = 2) -> None:
        self.meetings = meetings or []
        self.page_size = page_size
        self.source = MockSource()
        self.source.add("GET", FATHOM, handler=self._list)

    def _list(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        after = (
            datetime.fromisoformat(params["created_after"]) if "created_after" in params else None
        )
        before = (
            datetime.fromisoformat(params["created_before"]) if "created_before" in params else None
        )
        found = [
            m
            for m in self.meetings
            if (after is None or datetime.fromisoformat(m["created_at"]) > after)
            and (before is None or datetime.fromisoformat(m["created_at"]) <= before)
        ]
        offset = int(params.get("cursor", 0))
        page = found[offset : offset + self.page_size]
        more = offset + self.page_size < len(found)
        return httpx.Response(
            200,
            json={
                "limit": self.page_size,
                "next_cursor": str(offset + self.page_size) if more else None,
                "items": page,
            },
        )

    def calls(self) -> list[dict[str, str]]:
        return [dict(r.url.params) for r in self.source.requests]


def fathom_signed(
    payload: Any,
    *,
    key: bytes = FATHOM_KEY,
    delivery: str = "msg_001",
    timestamp: int | None = None,
    extra: list[str] | None = None,
) -> WebhookRequest:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    digest = hmac.new(key, f"{delivery}.{stamp}.".encode() + body, hashlib.sha256).digest()
    signatures = [*(extra or []), "v1," + base64.b64encode(digest).decode()]
    return WebhookRequest(
        body=body,
        headers={
            "webhook-id": delivery,
            "webhook-timestamp": stamp,
            "webhook-signature": " ".join(signatures),
        },
    )


def fireflies_transcript(number: int = 1, date: str = "2026-03-05T16:00:00.000Z", **fields: Any):
    data = {
        "id": f"ff{number}",
        "title": f"Planning {number}",
        "date": 1772726400000,
        "dateString": date,
        "duration": 42.5,
        "organizer_email": "alice@acme.example",
        "participants": ["alice@acme.example", "bob@partner.example"],
        "speakers": [{"name": "Alice"}, {"name": "Bob"}],
        "sentences": [
            {"speaker_name": "Alice", "text": "Welcome all.", "start_time": 1.5},
            {"speaker_name": "Alice", "text": "First topic.", "start_time": 4},
            {"speaker_name": "Bob", "text": "Ready.", "start_time": 3725},
        ],
        "summary": {
            "overview": "Plans for the quarter.",
            "short_summary": "Short.",
            "action_items": "**Alice**\nSend the plan (00:12)\n\n**Bob**\nReview it",
        },
        "transcript_url": f"https://app.fireflies.ai/view/ff{number}",
        "video_url": "https://video.example/ff.mp4",
        "meeting_link": "https://zoom.example/j/1",
    }
    data.update(fields)
    return data


class Fireflies:
    """A Fireflies account; serves the list and single transcript queries."""

    def __init__(self, transcripts: list[dict] | None = None) -> None:
        self.transcripts = transcripts or []
        self.source = MockSource()
        self.source.add("POST", FIREFLIES, handler=self._graphql)
        self.errors: list[dict] = []

    def _graphql(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        variables = body["variables"]
        if self.errors:
            return httpx.Response(200, json={"errors": [self.errors[0]], "data": None})
        if "user {" in body["query"]:
            return httpx.Response(200, json={"data": {"user": {"name": "Alice", "email": "a@x"}}})
        if "transcript(id" in body["query"]:
            found = next((t for t in self.transcripts if t["id"] == variables["id"]), None)
            if found is None:
                error = {"code": "object_not_found", "message": "Not found", "friendly": True}
                return httpx.Response(404, json={"errors": [error], "data": {"transcript": None}})
            return httpx.Response(200, json={"data": {"transcript": found}})
        low = datetime.fromisoformat(variables["from"])
        high = datetime.fromisoformat(variables["to"])
        found = [
            t for t in self.transcripts if low <= datetime.fromisoformat(t["dateString"]) <= high
        ]
        page = found[variables["skip"] : variables["skip"] + variables["limit"]]
        return httpx.Response(200, json={"data": {"transcripts": page}})

    def queries(self) -> list[dict]:
        return [json.loads(r.content) for r in self.source.requests]


def fireflies_signed(
    payload: Any, *, secret: str = FIREFLIES_SECRET, signature: str | None = None
) -> WebhookRequest:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return WebhookRequest(
        body=body,
        headers={"X-Hub-Signature": signature or "sha256=" + hmac_sha256(secret, body)},
    )


def generic_signed(
    payload: Any,
    *,
    secret: str = GENERIC_SECRET,
    delivery: str | None = None,
    bearer: bool = False,
) -> WebhookRequest:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {secret}"
    else:
        headers["X-Syna-Signature"] = hmac_sha256(secret, body)
    if delivery:
        headers["X-Syna-Delivery"] = delivery
    return WebhookRequest(body=body, headers=headers)
