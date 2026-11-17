"""A fake Slack workspace behind the Web API, trimmed to what the connector reads."""

import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from syna_connector_sdk import WebhookRequest, hmac_sha256
from syna_connector_sdk.testing import ConnectorTester, MockSource
from syna_connector_slack import SlackConnector

API = "https://slack.com/api"
WORKSPACE = "https://acme.slack.com"
NOW = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
SECRETS = {"bot_token": "xoxb-test-token-1234", "signing_secret": "sign-s3cret-value"}
CONFIG = {"channels": ["C0GENERAL"]}
ALL_SCOPES = (
    "channels:read,channels:history,groups:read,groups:history,users:read,chat:write,"
    "channels:manage"
)
GENERAL, SECRET_ROOM = "C0GENERAL", "G0SECRET1"


def at(day: str, clock: str = "09:00", n: int = 0) -> str:
    """The Slack timestamp of a moment of 2026, written as ``at("2026-03-10", "09:30")``."""
    moment = datetime.fromisoformat(f"{day}T{clock}:00+00:00")
    return f"{int(moment.timestamp())}.{n:06d}"


class Slack:
    """A workspace holding channels, people and messages, served as the Web API would."""

    def __init__(self, scopes: str | None = ALL_SCOPES) -> None:
        self.scopes = scopes
        self.channels: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.users: dict[str, dict[str, Any]] = {
            "U1": {
                "id": "U1",
                "name": "ada",
                "profile": {"display_name": "Ada", "real_name": "Ada L"},
            },
            "U2": {
                "id": "U2",
                "name": "grace",
                "profile": {"display_name": "", "real_name": "Grace H"},
            },
            "U3": {"id": "U3", "name": "linus", "profile": {}},
        }
        self.posted: list[dict[str, Any]] = []
        self.failures: list[dict[str, Any]] = []
        self.source = MockSource()
        for method in (
            "auth.test",
            "conversations.info",
            "conversations.list",
            "conversations.history",
            "conversations.replies",
            "users.info",
            "chat.postMessage",
        ):
            self.source.add(
                "POST" if method == "chat.postMessage" else "GET",
                f"{API}/{method}",
                handler=self._handler(method),
            )
        self.add_channel(GENERAL, "general")

    def add_channel(
        self,
        channel_id: str,
        name: str,
        *,
        private: bool = False,
        member: bool = True,
        members: int = 12,
        created: str = "2026-01-01",
        archived: bool = False,
    ) -> str:
        self.channels[channel_id] = {
            "id": channel_id,
            "name": name,
            "is_private": private,
            "is_member": member,
            "is_archived": archived,
            "num_members": members,
            "created": int(datetime.fromisoformat(f"{created}T00:00:00+00:00").timestamp()),
        }
        self.messages.setdefault(channel_id, [])
        return channel_id

    def post(
        self, ts: str, text: str, *, channel: str = GENERAL, user: str = "U1", **fields: Any
    ) -> dict[str, Any]:
        message = {"type": "message", "user": user, "text": text, "ts": ts, **fields}
        self.messages[channel].append(message)
        return message

    def reply(
        self, root: str, ts: str, text: str, *, channel: str = GENERAL, user: str = "U2", **fields
    ) -> dict[str, Any]:
        message = self.post(ts, text, channel=channel, user=user, thread_ts=root, **fields)
        self._count(channel, root)
        return message

    def find(self, ts: str, channel: str = GENERAL) -> dict[str, Any]:
        return next(m for m in self.messages[channel] if m["ts"] == ts)

    def edit(self, ts: str, text: str, *, channel: str = GENERAL, when: str | None = None) -> None:
        message = self.find(ts, channel)
        message["text"] = text
        message["edited"] = {"user": message["user"], "ts": when or at("2026-03-14", "10:00")}

    def delete(self, ts: str, *, channel: str = GENERAL) -> None:
        message = self.find(ts, channel)
        self.messages[channel].remove(message)
        if message.get("thread_ts") and message["thread_ts"] != ts:
            self._count(channel, message["thread_ts"])

    def _count(self, channel: str, root: str) -> None:
        replies = [
            m for m in self.messages[channel] if m.get("thread_ts") == root and m["ts"] != root
        ]
        parent = self.find(root, channel)
        if replies:
            latest = max(replies, key=lambda m: float(m["ts"]))["ts"]
            parent.update(thread_ts=root, reply_count=len(replies), latest_reply=latest)
        else:
            for key in ("thread_ts", "reply_count", "latest_reply"):
                parent.pop(key, None)

    def fail(
        self,
        method: str,
        *,
        error: str | None = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
        times: int | None = None,
        after: int = 0,
        **extra: Any,
    ) -> None:
        """Make a method fail (``times`` calls, or for ever) after ``after`` good answers."""
        self.failures.append(
            {
                "method": method,
                "error": error,
                "status": status,
                "headers": headers,
                "left": times,
                "after": after,
                **extra,
            }
        )

    def calls(self, method: str) -> list[dict[str, str]]:
        """Query parameters of the requests sent to a method, in order."""
        return [dict(r.url.params) for r in self.source.requests if r.url.path == f"/api/{method}"]

    def tester(self, **config: Any) -> ConnectorTester:
        return ConnectorTester(
            SlackConnector(), source=self.source, config={**CONFIG, **config}, secrets=SECRETS
        )

    def _handler(self, method: str):
        def handle(request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            for failure in self.failures:
                if failure["method"] == method and failure["left"] != 0:
                    if failure["after"]:
                        failure["after"] -= 1
                        continue
                    if failure["left"] is not None:
                        failure["left"] -= 1
                    extra = {
                        k: v
                        for k, v in failure.items()
                        if k not in ("method", "error", "status", "headers", "left", "after")
                    }
                    body = (
                        {"ok": False, "error": failure["error"], **extra}
                        if failure["error"]
                        else None
                    )
                    return httpx.Response(failure["status"], json=body, headers=failure["headers"])
            if method == "chat.postMessage":
                params = json.loads(request.content)
            data = getattr(self, "_" + method.replace(".", "_"))(params)
            headers = {"x-oauth-scopes": self.scopes} if self.scopes is not None else {}
            if data.get("ok") is None:
                data = {"ok": True, **data}
            return httpx.Response(200, json=data, headers=headers)

        return handle

    @staticmethod
    def _error(code: str) -> dict[str, Any]:
        return {"ok": False, "error": code}

    def _auth_test(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"url": f"{WORKSPACE}/", "team": "Acme", "user": "syna", "team_id": "T1"}

    def _conversations_info(self, params: dict[str, Any]) -> dict[str, Any]:
        channel = self.channels.get(params["channel"])
        if channel is None or (channel["is_private"] and not channel["is_member"]):
            return self._error("channel_not_found")
        return {"channel": channel}

    def _conversations_list(self, params: dict[str, Any]) -> dict[str, Any]:
        wanted = params["types"].split(",")
        found = [
            c
            for c in self.channels.values()
            if ("private_channel" if c["is_private"] else "public_channel") in wanted
            and not (c["is_archived"] and params.get("exclude_archived") == "true")
            and (c["is_member"] or not c["is_private"])
        ]
        return _paged(found, "channels", params, size=2)

    def _conversations_history(self, params: dict[str, Any]) -> dict[str, Any]:
        channel = self.channels.get(params["channel"])
        if channel is None:
            return self._error("channel_not_found")
        if not channel["is_member"]:
            return self._error("not_in_channel")
        low, high = float(params.get("oldest", 0)), float(params.get("latest", "inf"))
        inclusive = params.get("inclusive") == "true"
        found = [
            m
            for m in self.messages[params["channel"]]
            if (m.get("thread_ts") in (None, m["ts"]) or m.get("subtype") == "thread_broadcast")
            and (low <= float(m["ts"]) if inclusive else low < float(m["ts"]))
            and (float(m["ts"]) <= high if inclusive else float(m["ts"]) < high)
        ]
        found.sort(key=lambda m: float(m["ts"]), reverse=True)
        return _paged(found, "messages", params)

    def _conversations_replies(self, params: dict[str, Any]) -> dict[str, Any]:
        root = params["ts"]
        thread = [
            m
            for m in self.messages[params["channel"]]
            if m["ts"] == root or m.get("thread_ts") == root
        ]
        if not thread:
            return self._error("thread_not_found")
        thread.sort(key=lambda m: float(m["ts"]))
        return _paged(thread, "messages", params)

    def _users_info(self, params: dict[str, Any]) -> dict[str, Any]:
        user = self.users.get(params["user"])
        return {"user": user} if user else self._error("user_not_found")

    def _chat_postMessage(self, params: dict[str, Any]) -> dict[str, Any]:
        channel = self.channels.get(params["channel"])
        if channel is None:
            return self._error("channel_not_found")
        if not channel["is_member"]:
            return self._error("not_in_channel")
        self.posted.append(params)
        return {"channel": params["channel"], "ts": at("2026-03-15", "11:00", 7)}


def _paged(found: list[dict[str, Any]], key: str, params: dict[str, Any], size: int | None = None):
    """A listing served ``limit`` entries at a time with a cursor, the way Slack does."""
    size = size or int(params.get("limit", 100))
    offset = int(params.get("cursor") or 0)
    page = found[offset : offset + size]
    more = offset + size < len(found)
    return {
        key: page,
        "has_more": more,
        "response_metadata": {"next_cursor": str(offset + size) if more else ""},
    }


def signed(
    payload: Any,
    *,
    secret: str = SECRETS["signing_secret"],
    timestamp: int | None = None,
    headers: dict[str, str] | None = None,
) -> WebhookRequest:
    """An Events API request signed the way Slack signs it (``v0:timestamp:body``)."""
    body = json.dumps(payload).encode()
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = "v0=" + hmac_sha256(secret, f"v0:{stamp}:".encode() + body)
    return WebhookRequest(
        body=body,
        headers={
            "Content-Type": "application/json",
            "X-Slack-Request-Timestamp": stamp,
            "X-Slack-Signature": signature,
            **(headers or {}),
        },
    )


def event(inner: dict[str, Any], event_id: str = "Ev0001", **wrapper: Any) -> dict[str, Any]:
    return {
        "type": "event_callback",
        "team_id": "T1",
        "event_id": event_id,
        "event_time": 1773446400,
        "event": inner,
        **wrapper,
    }


def new_message(ts: str, text: str = "hello", channel: str = GENERAL, **fields: Any) -> dict:
    return {
        "type": "message",
        "channel": channel,
        "channel_type": "channel",
        "user": "U1",
        "text": text,
        "ts": ts,
        **fields,
    }
