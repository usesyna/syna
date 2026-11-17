"""The generic provider: transcripts pushed by any tool, as JSON."""

import hashlib
from datetime import UTC
from typing import Any

from syna_connector_sdk import (
    WebhookRejectedError,
    WebhookRequest,
    secrets_equal,
    verify_hmac_sha256,
)

from .config import MIN_SECRET_LENGTH, TranscriptsConfig
from .meeting import ActionItem, Meeting, Segment, parse_moment
from .subtitles import parse_subtitles

SIGNATURE_HEADER = "X-Syna-Signature"
DELIVERY_HEADER = "X-Syna-Delivery"


def authenticate(config: TranscriptsConfig, request: WebhookRequest, secret: str) -> None:
    """Refuse a request that does not carry the shared secret, or a signature made with it."""
    if len(secret) < MIN_SECRET_LENGTH:
        raise WebhookRejectedError(
            "This connection has no usable secret, so incoming transcripts cannot be trusted.",
            fix=f"Save a secret of at least {MIN_SECRET_LENGTH} characters in the connection.",
        )
    if config.authentication == "bearer":
        scheme, _, token = (request.header("Authorization") or "").partition(" ")
        genuine = scheme.lower() == "bearer" and secrets_equal(secret, token.strip())
    else:
        signature = (request.header(SIGNATURE_HEADER) or "").strip()
        genuine = verify_hmac_sha256(secret, request.body, signature.removeprefix("sha256="))
    if not genuine:
        raise WebhookRejectedError(
            "The request is not signed with the secret of this connection.",
            fix="Check that the sending tool uses the same secret and authentication.",
        )


def delivery_id(request: WebhookRequest) -> str:
    """The identifier chosen by the sender or, without one, the fingerprint of the body."""
    return request.header(DELIVERY_HEADER) or "sha256:" + hashlib.sha256(request.body).hexdigest()


def parse_payload(payload: Any) -> Meeting:
    """The meeting described by a payload; raises a rejection that says what to change."""
    if not isinstance(payload, dict):
        raise _unusable("The payload must be a JSON object.")
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise _unusable("The payload needs a 'title'.")
    try:
        started = parse_moment(payload.get("started_at"))
    except ValueError:
        raise _unusable(
            "'started_at' is not a date: use ISO 8601, like 2026-03-01T09:30:00Z."
        ) from None
    given = payload.get("id")
    if given not in (None, ""):
        if isinstance(given, bool) or not isinstance(given, str | int):
            raise _unusable("'id' must be a string or a number.")
        external_id = str(given)
    elif started is None:
        raise _unusable(
            "The payload needs a 'started_at' (or an 'id'): without them, two meetings "
            "with the same title could not be told apart."
        )
    else:
        # The same meeting sent twice is the same item.
        fingerprint = f"{title.strip()}\n{started.astimezone(UTC).isoformat()}"
        external_id = "sha256:" + hashlib.sha256(fingerprint.encode()).hexdigest()[:32]

    segments, text = _speech(payload)
    url = payload.get("url")
    return Meeting(
        external_id=external_id,
        provider="generic",
        title=title.strip(),
        started_at=started,
        duration_seconds=_seconds(payload.get("duration_seconds"), "duration_seconds"),
        participants=_participants(payload.get("participants")),
        url=url if isinstance(url, str) and url.startswith(("https://", "http://")) else None,
        summary=_string(payload, "summary"),
        action_items=_actions(payload.get("action_items")),
        segments=segments,
        transcript_text=text,
    )


def _speech(payload: dict[str, Any]) -> tuple[tuple[Segment, ...], str]:
    segments, transcript = payload.get("segments"), payload.get("transcript")
    if segments is not None:
        if not isinstance(segments, list):
            raise _unusable("'segments' must be a list of {speaker, start, text}.")
        found = []
        for entry in segments:
            if not isinstance(entry, dict) or not isinstance(entry.get("text", ""), str):
                raise _unusable("Each segment must be an object with a 'text'.")
            if text := entry.get("text", "").strip():
                speaker = entry.get("speaker")
                found.append(
                    Segment(
                        speaker.strip() if isinstance(speaker, str) and speaker.strip() else None,
                        _start(entry.get("start")),
                        text,
                    )
                )
        return tuple(found), ""
    if isinstance(transcript, str):
        parsed = parse_subtitles(transcript)
        return (tuple(parsed), "") if parsed is not None else ((), transcript.strip())
    raise _unusable("The payload needs 'segments', or a 'transcript' as text, WebVTT or SRT.")


def _start(value: Any) -> float | None:
    """Seconds, written as a number or as ``MM:SS`` or ``HH:MM:SS``."""
    if value in (None, ""):
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            parts = [float(part) for part in value.split(":")]
        except ValueError:
            parts = []
        if 1 <= len(parts) <= 3:
            return sum(part * 60**power for power, part in enumerate(reversed(parts)))
    raise _unusable("'start' must be seconds, or a time such as 00:12:30.")


def _seconds(value: Any, name: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise _unusable(f"'{name}' must be a number of seconds.")
    return int(value)


def _participants(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise _unusable("'participants' must be a list of names.")
    names = []
    for entry in value:
        name = (entry.get("name") or entry.get("email")) if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(dict.fromkeys(names))


def _actions(value: Any) -> tuple[ActionItem, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise _unusable("'action_items' must be a list.")
    found = []
    for entry in value:
        if isinstance(entry, dict):
            text, owner = entry.get("text"), entry.get("assignee")
            done = bool(entry.get("done"))
        else:
            text, owner, done = entry, None, False
        if isinstance(text, str) and text.strip():
            found.append(ActionItem(text.strip(), owner if isinstance(owner, str) else None, done))
    return tuple(found)


def _string(payload: dict[str, Any], name: str) -> str:
    value = payload.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _unusable(f"'{name}' must be text.")
    return value


def _unusable(message: str) -> WebhookRejectedError:
    return WebhookRejectedError(
        message, fix="Change what the sending tool sends to Syna.", status_code=422
    )
