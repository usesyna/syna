"""From an event of the Google Calendar API to a Syna item.

What an event says (its title, description, location, the names of its attendees) is
written by whoever created it: it is kept as text and metadata, never read as instructions.
"""

import re
from datetime import UTC, date, datetime, time
from html.parser import HTMLParser
from typing import Any

from syna_connector_sdk import Author, Item

ITEM_TYPE = "event"
#: Events that are not meetings: they are left out.
SKIPPED_TYPES = frozenset({"workingLocation", "outOfOffice", "focusTime", "birthday"})
MAX_DESCRIPTION = 20_000
MAX_ATTENDEES = 200
MAX_LINKS = 20

_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_BREAKS = {"br", "p", "div", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}


class _Text(HTMLParser):
    """The text of an HTML description, its links as plain addresses."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BREAKS:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if _URL.fullmatch(href):
                self.parts.append(f" {href} ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def description_text(description: str | None) -> str:
    """The description as plain text: Google Calendar keeps it as HTML or as text."""
    raw = (description or "").strip()
    if not raw:
        return ""
    if re.search(r"<[a-zA-Z/][^>]*>", raw):
        parser = _Text()
        parser.feed(raw)
        parser.close()
        raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.replace("\r", "").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(text) > MAX_DESCRIPTION:
        text = (
            text[:MAX_DESCRIPTION].rstrip() + "\n\n(The description continues in Google Calendar.)"
        )
    return text


def _instant(value: dict[str, Any] | None) -> tuple[str | None, bool]:
    """When an event starts or ends, in UTC (``2026-12-02T09:00:00Z``), or the day of an
    all-day event (``2026-12-02``); and whether it is a whole day."""
    if not value:
        return None, False
    if value.get("dateTime"):
        moment = datetime.fromisoformat(value["dateTime"])
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), False
    if value.get("date"):
        return date.fromisoformat(value["date"]).isoformat(), True
    return None, False


def _moment(value: dict[str, Any] | None) -> datetime | None:
    if not value:
        return None
    if value.get("dateTime"):
        moment = datetime.fromisoformat(value["dateTime"])
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    if value.get("date"):
        return datetime.combine(date.fromisoformat(value["date"]), time(), UTC)
    return None


def span(event: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    """When an event starts and ends; an all-day event from midnight UTC of its days."""
    begins = _moment(event.get("start"))
    return begins, _moment(event.get("end")) or begins


def _person(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if not entry or not (entry.get("email") or entry.get("displayName")):
        return None
    return {
        "email": (entry.get("email") or "").lower() or None,
        "name": (entry.get("displayName") or "").strip() or None,
    }


def _attendees(event: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for entry in (event.get("attendees") or [])[:MAX_ATTENDEES]:
        person = _person(entry)
        # A room or a piece of equipment booked for the meeting is not a person.
        if person is None or entry.get("resource"):
            continue
        found.append(
            {
                **person,
                "response": entry.get("responseStatus") or "needsAction",
                "organizer": bool(entry.get("organizer")),
                "optional": bool(entry.get("optional")),
                "self": bool(entry.get("self")),
            }
        )
    return found


def _links(event: dict[str, Any], description: str) -> list[dict[str, str]]:
    """The addresses an attendee may need: the video call, attachments, links written in the
    location and the description. Only http and https."""
    found: dict[str, str] = {}

    def add(url: str | None, label: str) -> None:
        if url and _URL.fullmatch(url) and url not in found:
            found[url] = label

    conference = event.get("conferenceData") or {}
    solution = (conference.get("conferenceSolution") or {}).get("name") or "Video call"
    for entry in conference.get("entryPoints") or []:
        if entry.get("entryPointType") == "video":
            add(entry.get("uri"), solution)
    add(event.get("hangoutLink"), "Google Meet")
    for attachment in event.get("attachments") or []:
        add(attachment.get("fileUrl"), attachment.get("title") or "Attachment")
    for text in (event.get("location") or "", description):
        for url in _URL.findall(text):
            add(url.rstrip(".,;:"), "Link")
    return [{"url": url, "label": label} for url, label in list(found.items())[:MAX_LINKS]]


def conference_link(links: list[dict[str, str]], event: dict[str, Any]) -> str | None:
    video = {
        entry.get("uri") for entry in (event.get("conferenceData") or {}).get("entryPoints") or []
    }
    video.add(event.get("hangoutLink"))
    return next((link["url"] for link in links if link["url"] in video), None)


def _when(start: str | None, end: str | None, all_day: bool, zone: str | None) -> str:
    if start is None:
        return "Unknown"
    if all_day:
        return start if end in (None, start) else f"{start} (all day, until {end}, excluded)"
    shown = f"{start} to {end}" if end else start
    return f"{shown} UTC" + (f" (calendar time zone {zone})" if zone else "")


def _line(person: dict[str, Any], *details: str) -> str:
    name, email = person.get("name"), person.get("email")
    who = f"{name} ({email})" if name and email else (name or email or "")
    extra = [detail for detail in details if detail]
    return f"- {who}" + (f": {', '.join(extra)}" if extra else "")


def skipped(event: dict[str, Any]) -> bool:
    """An event that is not a meeting: a working location, out of office, focus time."""
    return event.get("eventType") in SKIPPED_TYPES


def cancelled(event: dict[str, Any]) -> bool:
    return event.get("status") == "cancelled"


def external_id(calendar: str, event_id: str) -> str:
    return f"{calendar}/{event_id}"


def event_item(calendar: str, event: dict[str, Any]) -> Item:
    start, all_day = _instant(event.get("start"))
    end, _ = _instant(event.get("end"))
    zone = (event.get("start") or {}).get("timeZone")
    organizer = _person(event.get("organizer"))
    attendees = _attendees(event)
    description = description_text(event.get("description"))
    links = _links(event, description)
    location = " ".join((event.get("location") or "").split()) or None

    sections = [f"**When:** {_when(start, end, all_day, zone)}"]
    if location:
        sections.append(f"**Where:** {location}")
    if organizer:
        sections.append("**Organizer:** " + _line(organizer)[2:])
    if attendees:
        lines = [
            _line(
                person,
                "organizer" if person["organizer"] else "",
                "optional" if person["optional"] else "",
                person["response"],
            )
            for person in attendees
        ]
        sections.append("## Attendees\n\n" + "\n".join(lines))
    if links:
        sections.append(
            "## Links\n\n" + "\n".join(f"- {link['label']}: {link['url']}" for link in links)
        )
    if description:
        sections.append("## Description\n\n" + description)

    created = event.get("created")
    updated = event.get("updated")
    author = None
    if organizer:
        author = Author(
            name=organizer["name"] or organizer["email"], external_id=organizer["email"]
        )
    return Item(
        external_id=external_id(calendar, event["id"]),
        type=ITEM_TYPE,
        title=(event.get("summary") or "").strip() or "Untitled event",
        body="\n\n".join(sections),
        url=event.get("htmlLink") if _URL.fullmatch(event.get("htmlLink") or "") else None,
        author=author,
        created_at=datetime.fromisoformat(created) if created else None,
        updated_at=datetime.fromisoformat(updated) if updated else None,
        metadata={
            "calendar": calendar,
            "start": start,
            "end": end,
            "all_day": all_day,
            "time_zone": zone,
            "status": event.get("status") or "confirmed",
            "location": location,
            "organizer": organizer,
            "attendees": attendees,
            "conference": conference_link(links, event),
            "links": links,
            "recurring_event_id": event.get("recurringEventId"),
        },
    )
