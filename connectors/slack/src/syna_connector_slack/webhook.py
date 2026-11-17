"""Reading the requests Slack sends to the Events API address.

Payloads carry the text of a message in a form that differs from what the Web API returns
(and omit the rest of a thread or of a day), so the connector only takes coordinates from
them and reads the messages again: a webhook and a sync then produce identical items.
"""

import time
from dataclasses import dataclass
from typing import Any

from syna_connector_sdk import WebhookRejectedError, WebhookRequest, verify_hmac_sha256

from .mapping import CONTENT_SUBTYPES

#: Slack asks to refuse requests older than this, to defeat replays.
MAX_AGE_SECONDS = 300


@dataclass(frozen=True)
class Change:
    """Something that happened in a channel and affects what was imported."""

    #: ``day``, ``thread``, ``deleted`` (the channel is gone) or ``private`` (it became private).
    kind: str
    channel: str
    #: Timestamp of the message that changed; for a thread, of its first message.
    ts: str = ""
    #: Whether the channel is private, when the payload says so.
    private: bool | None = None


def verify(request: WebhookRequest, signing_secret: str, now: float | None = None) -> None:
    """Refuse a request that Slack did not sign recently with the signing secret."""
    timestamp = request.header("X-Slack-Request-Timestamp") or ""
    signature = request.header("X-Slack-Signature") or ""
    if not signing_secret:
        raise WebhookRejectedError(
            "This connection has no signing secret, so incoming events cannot be trusted.",
            fix="Save the Signing Secret of the Slack app (Basic Information) in the connection.",
        )
    if not (timestamp.isascii() and timestamp.isdigit()):
        raise WebhookRejectedError("The request has no valid Slack timestamp.", status_code=400)
    if abs((time.time() if now is None else now) - int(timestamp)) > MAX_AGE_SECONDS:
        raise WebhookRejectedError(
            "The request is older than five minutes, so it is refused as a possible replay.",
            fix="If this keeps happening, check that the clock of the Syna server is correct.",
        )
    signed = b"v0:" + timestamp.encode() + b":" + request.body
    if not signature.startswith("v0=") or not verify_hmac_sha256(
        signing_secret, signed, signature.removeprefix("v0=")
    ):
        raise WebhookRejectedError(
            "The signature of the request does not match the signing secret.",
            fix="Check that the connection holds the Signing Secret of the Slack app.",
        )


def url_verification_challenge(request: WebhookRequest) -> str | None:
    """The value Slack expects back when it checks the address, for an authenticated request.

    Slack sends it once, when the address is saved under Event Subscriptions. The endpoint
    answers with this text as the body of its response.
    """
    try:
        payload = request.json()
    except WebhookRejectedError:
        return None
    if isinstance(payload, dict) and payload.get("type") == "url_verification":
        return str(payload.get("challenge", ""))
    return None


def parse_event(event: dict[str, Any]) -> Change | None:
    """The change an event describes; ``None`` for the events the connector ignores.

    Raises ``KeyError``, ``TypeError`` or ``AttributeError`` on a malformed event.
    """
    kind = event["type"]
    if kind in ("channel_deleted", "group_deleted"):
        return Change("deleted", event["channel"])
    if kind != "message" or event.get("channel_type") in ("im", "mpim"):
        # Direct messages are never imported.
        return None
    channel, subtype = event["channel"], event.get("subtype")
    private = event["channel_type"] == "group" if "channel_type" in event else None
    if subtype == "channel_convert_to_private":
        return Change("private", channel, private=True)
    if subtype == "message_changed":
        ts, thread = event["message"]["ts"], event["message"].get("thread_ts")
    elif subtype == "message_deleted":
        ts, thread = event["deleted_ts"], (event.get("previous_message") or {}).get("thread_ts")
    elif subtype in CONTENT_SUBTYPES:
        ts, thread = event["ts"], event.get("thread_ts")
    else:
        return None
    return Change("thread" if thread else "day", channel, thread or ts, private)
