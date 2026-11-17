"""Fireflies: the GraphQL API and the signed webhook."""

import hashlib
import hmac
import re
from datetime import UTC, datetime
from typing import Any

from syna_connector_sdk import WebhookRejectedError, WebhookRequest

from .meeting import ActionItem, Meeting, Segment, parse_moment

API = "https://api.fireflies.ai/graphql"
PAGE_SIZE = 50

_FIELDS = """
  id
  title
  date
  dateString
  duration
  organizer_email
  participants
  speakers { name }
  sentences { speaker_name text start_time }
  summary { overview short_summary action_items }
  transcript_url
  video_url
  meeting_link
"""
LIST_QUERY = (
    "query Transcripts($from: DateTime, $to: DateTime, $limit: Int, $skip: Int) {"
    "  transcripts(fromDate: $from, toDate: $to, limit: $limit, skip: $skip) {"
    f"{_FIELDS}  }}}}"
)
ONE_QUERY = f"query Transcript($id: String!) {{ transcript(id: $id) {{{_FIELDS}}} }}"
USER_QUERY = "query { user { name email } }"

#: Events that mean a transcript was created or changed (webhooks V1 and V2).
TRANSCRIPT_EVENTS = {"meeting.transcribed", "meeting.summarized", "Transcription completed"}


def parse_transcript(data: dict[str, Any]) -> Meeting | None:
    """A transcript of the API; ``None`` while it has no speech.

    Raises ``KeyError``, ``TypeError``, ``AttributeError`` or ``ValueError`` on a malformed one.
    """
    segments = tuple(
        Segment(sentence.get("speaker_name") or None, sentence.get("start_time"), text)
        for sentence in data.get("sentences") or []
        if (text := (sentence.get("text") or "").strip())
    )
    if not segments:
        return None
    summary = data.get("summary") or {}
    names = [speaker["name"] for speaker in data.get("speakers") or [] if speaker.get("name")]
    people = dict.fromkeys([*names, *(data.get("participants") or [])])
    minutes = data.get("duration")
    organizer = data.get("organizer_email")
    return Meeting(
        external_id=str(data["id"]),
        provider="fireflies",
        title=(data.get("title") or "").strip(),
        started_at=_started(data),
        duration_seconds=round(minutes * 60) if minutes else None,
        participants=tuple(name for name in people if name),
        organizer=organizer or None,
        url=data.get("transcript_url") or data.get("video_url") or data.get("meeting_link"),
        summary=(summary.get("overview") or summary.get("short_summary") or "").strip(),
        action_items=_actions(summary.get("action_items") or ""),
        segments=segments,
    )


def _actions(text: str) -> tuple[ActionItem, ...]:
    """Fireflies writes action items as lines under a ``**Name**`` line for each assignee."""
    items, owner = [], None
    for line in (line.strip() for line in text.splitlines()):
        if heading := re.fullmatch(r"\*\*(.+)\*\*:?", line):
            owner = heading[1].strip()
        elif line:
            items.append(ActionItem(line, owner))
    return tuple(items)


def _started(data: dict[str, Any]) -> datetime | None:
    if data.get("dateString"):
        return parse_moment(data["dateString"])
    date = data.get("date")
    if not date:
        return None
    # Milliseconds since 1970, or seconds in older records.
    return datetime.fromtimestamp(date / 1000 if date > 1e11 else date, UTC)


def verify(request: WebhookRequest, secret: str) -> None:
    """Refuse a request that is not signed with the signing secret (``sha256=<hex>``)."""
    if not secret:
        raise WebhookRejectedError(
            "This connection has no signing secret, so incoming events cannot be trusted.",
            fix="Enter a signing secret in the Fireflies webhook settings and save it here.",
        )
    signature = (request.header("X-Hub-Signature") or "").strip().lower()
    expected = "sha256=" + hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise WebhookRejectedError(
            "The signature of the request does not match the signing secret.",
            fix="Check that the connection holds the signing secret of the Fireflies webhook.",
        )


def parse_delivery(payload: Any) -> tuple[str, str] | None:
    """The transcript an event is about and the identifier of the delivery.

    ``None`` for events that change no transcript. Fireflies sends no delivery identifier:
    the transcript, the event and the reprocessing time identify it, and a retry keeps all
    three. Raises ``KeyError``, ``TypeError`` or ``AttributeError`` on a malformed payload.
    """
    event = payload.get("event") or payload.get("eventType")
    if event not in TRANSCRIPT_EVENTS:
        return None
    meeting = payload.get("meeting_id") or payload["meetingId"]
    return str(meeting), f"{meeting}:{event}:{payload.get('reprocessed_at', 0)}"
