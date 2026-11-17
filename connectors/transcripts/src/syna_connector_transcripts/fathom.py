"""Fathom: the meetings API and the signed webhook."""

import base64
import binascii
import hashlib
import hmac
import time
from typing import Any

from syna_connector_sdk import WebhookRejectedError, WebhookRequest

from .meeting import ActionItem, Meeting, Segment, parse_moment

API = "https://api.fathom.ai/external/v1"
MAX_AGE_SECONDS = 300


def parse_meeting(data: dict[str, Any]) -> Meeting | None:
    """A meeting of the API or of a webhook; ``None`` while its transcript is not ready.

    Raises ``KeyError``, ``TypeError``, ``AttributeError`` or ``ValueError`` on a malformed one.
    """
    transcript = data.get("transcript")
    if not transcript:
        return None
    started = parse_moment(
        data.get("recording_start_time") or data.get("scheduled_start_time") or data["created_at"]
    )
    ended = parse_moment(data.get("recording_end_time"))
    segments = tuple(
        Segment(
            ((entry.get("speaker") or {}).get("display_name") or None),
            _clock(entry.get("timestamp")),
            entry["text"].strip(),
        )
        for entry in transcript
        if (entry.get("text") or "").strip()
    )
    if not segments:
        return None
    invitees = [(i.get("name") or i.get("email")) for i in data.get("calendar_invitees") or []]
    speakers = [s.speaker for s in segments]
    organizer = (data.get("recorded_by") or {}).get("name")
    people = dict.fromkeys(name for name in [*invitees, *speakers, organizer] if name)
    return Meeting(
        external_id=str(data["recording_id"]),
        provider="fathom",
        title=(data.get("title") or data.get("meeting_title") or "").strip(),
        started_at=started,
        duration_seconds=int((ended - started).total_seconds()) if ended and started else None,
        participants=tuple(people),
        organizer=organizer,
        # The private address of the recording, not the public share link.
        url=data.get("url") or data.get("share_url"),
        summary=((data.get("default_summary") or {}).get("markdown_formatted") or "").strip(),
        action_items=tuple(
            ActionItem(
                item["description"],
                (item.get("assignee") or {}).get("name"),
                bool(item.get("completed")),
            )
            for item in data.get("action_items") or []
        ),
        segments=segments,
    )


def _clock(value: Any) -> float | None:
    """Seconds of a ``HH:MM:SS`` timestamp."""
    if not isinstance(value, str):
        return None
    try:
        hours, minutes, seconds = (float(part) for part in value.split(":"))
    except ValueError:
        return None
    return hours * 3600 + minutes * 60 + seconds


def verify(request: WebhookRequest, secret: str, now: float | None = None) -> str:
    """Refuse a request Fathom did not sign recently; returns its delivery identifier.

    Fathom follows the Standard Webhooks scheme: ``webhook-signature`` carries one or more
    ``v1,<base64>`` signatures of ``<id>.<timestamp>.<body>``, keyed with the decoded secret.
    """
    delivery = request.header("webhook-id") or ""
    timestamp = request.header("webhook-timestamp") or ""
    if not secret:
        raise WebhookRejectedError(
            "This connection has no webhook secret, so incoming meetings cannot be trusted.",
            fix="Save in the connection the secret shown when the webhook was created in Fathom.",
        )
    if not delivery or not (timestamp.isascii() and timestamp.isdigit()):
        raise WebhookRejectedError("The request has no valid Fathom headers.", status_code=400)
    if abs((time.time() if now is None else now) - int(timestamp)) > MAX_AGE_SECONDS:
        raise WebhookRejectedError(
            "The request is older than five minutes, so it is refused as a possible replay.",
            fix="If this keeps happening, check that the clock of the Syna server is correct.",
        )
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        raise WebhookRejectedError(
            "The webhook secret of the connection is not a Fathom secret.",
            fix="Copy the whole secret, which starts with whsec_, from the webhook in Fathom.",
        ) from None
    signed = f"{delivery}.{timestamp}.".encode() + request.body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    received = [
        part.partition(",")[2] for part in (request.header("webhook-signature") or "").split()
    ]
    if not any(hmac.compare_digest(expected, candidate) for candidate in received):
        raise WebhookRejectedError(
            "The signature of the request does not match the webhook secret.",
            fix="Check that the connection holds the secret of this webhook in Fathom.",
        )
    return delivery
