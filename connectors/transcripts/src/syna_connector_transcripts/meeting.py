"""What every provider is turned into: a meeting, and the item that represents it."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from syna_connector_sdk import Author, Item, ItemType


@dataclass(frozen=True)
class Segment:
    """A stretch of speech. ``start`` is in seconds from the beginning of the recording."""

    speaker: str | None
    start: float | None
    text: str


@dataclass(frozen=True)
class ActionItem:
    text: str
    assignee: str | None = None
    done: bool = False


@dataclass(frozen=True)
class Meeting:
    external_id: str
    provider: str
    title: str
    started_at: datetime | None = None
    duration_seconds: int | None = None
    participants: tuple[str, ...] = ()
    organizer: str | None = None
    url: str | None = None
    summary: str = ""
    action_items: tuple[ActionItem, ...] = ()
    segments: tuple[Segment, ...] = ()
    #: A transcript that carries no speaker or time, kept as it came.
    transcript_text: str = ""

    @property
    def has_transcript(self) -> bool:
        return bool(self.segments or self.transcript_text.strip())


def parse_moment(value: Any) -> datetime | None:
    """A timezone-aware time from an ISO 8601 string (UTC when no offset is given)."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("a date and time must be written as text")
    moment = datetime.fromisoformat(value.strip())
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def format_clock(seconds: float) -> str:
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def meeting_item(meeting: Meeting) -> Item:
    """The item of a meeting: one readable page with the summary, the actions and the speech."""
    when = meeting.started_at.astimezone(UTC) if meeting.started_at else None
    title = meeting.title.strip() or (
        f"Meeting on {when.date().isoformat()}" if when else "Untitled meeting"
    )
    facts = []
    if when:
        facts.append(f"Meeting on {when:%Y-%m-%d} at {when:%H:%M} UTC")
    if meeting.duration_seconds:
        facts.append(_duration(meeting.duration_seconds))
    blocks = [", ".join(facts) + "." if facts else ""]
    if meeting.participants:
        blocks.append("Participants: " + ", ".join(meeting.participants) + ".")
    if meeting.url:
        blocks.append(f"Recording: {meeting.url}")
    if meeting.summary.strip():
        blocks.append("## Summary\n\n" + _demote(meeting.summary.strip()))
    if meeting.action_items:
        blocks.append("## Action items\n\n" + "\n".join(_action(a) for a in meeting.action_items))
    if meeting.has_transcript:
        blocks.append("## Transcript\n\n" + _transcript(meeting))

    metadata: dict[str, Any] = {
        "provider": meeting.provider,
        "participants": list(meeting.participants),
        "action_items": len(meeting.action_items),
    }
    # The assignees as the provider gave them, so that a name nobody else carries is still
    # read as the owner of its action and not as the end of its text.
    if owners := [
        {"text": item.text.strip(), "assignee": item.assignee.strip()}
        for item in meeting.action_items
        if item.assignee and item.assignee.strip()
    ]:
        metadata["action_owners"] = owners
    if when:
        metadata["started_at"] = when.isoformat()
    if meeting.duration_seconds:
        metadata["duration_seconds"] = meeting.duration_seconds
    return Item(
        external_id=meeting.external_id,
        type=ItemType.TRANSCRIPT,
        title=title,
        body="\n\n".join(block for block in blocks if block),
        url=meeting.url,
        author=Author(name=meeting.organizer) if meeting.organizer else None,
        created_at=meeting.started_at,
        updated_at=meeting.started_at,
        metadata=metadata,
    )


def _duration(seconds: int) -> str:
    minutes = max(1, int(seconds / 60 + 0.5))
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours, minutes = divmod(minutes, 60)
    text = f"{hours} hour{'' if hours == 1 else 's'}"
    return f"{text} {minutes} minutes" if minutes else text


def _demote(markdown: str) -> str:
    """Move the headings of a provider summary below the heading of its section."""
    return re.sub(r"^(#{1,4})(?=\s)", lambda match: "##" + match.group(1), markdown, flags=re.M)


def _action(item: ActionItem) -> str:
    owner = f" ({item.assignee})" if item.assignee else ""
    return f"- [{'x' if item.done else ' '}] {item.text.strip()}{owner}"


def _transcript(meeting: Meeting) -> str:
    """Speaker-labelled paragraphs: consecutive lines of one speaker read as one turn."""
    if not meeting.segments:
        return meeting.transcript_text.strip()
    turns: list[tuple[str | None, float | None, list[str]]] = []
    for segment in meeting.segments:
        if turns and turns[-1][0] == segment.speaker:
            turns[-1][2].append(segment.text)
        else:
            turns.append((segment.speaker, segment.start, [segment.text]))
    rendered = []
    for speaker, start, texts in turns:
        head = " · ".join(
            part
            for part in (
                f"**{speaker}**" if speaker else "",
                format_clock(start) if start is not None else "",
            )
            if part
        )
        rendered.append("\n".join(part for part in (head, " ".join(texts)) if part))
    return "\n\n".join(rendered)
