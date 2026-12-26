"""The prep of a meeting for one reader, and the notice sent before it starts."""

import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User, UserKind
from syna.connections.models import Connection, ConnectionScope, ConnectionState
from syna.errors import ApiError
from syna.meeting_actions.parsing import fold, written_actions
from syna.meeting_actions.service import TRANSCRIPT, provider_assignees
from syna.meeting_prep.schemas import (
    MeetingPrep,
    PrepAction,
    PrepAttendee,
    PrepLink,
    PrepSource,
)
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind
from syna.notifications import registry
from syna.permissions import Principal
from syna.search import service as search
from syna.workspaces import people
from syna.workspaces.models import WorkspaceMember

EVENT = "event"
# The calendar connectors whose events get a prep and a notice before they start.
CALENDAR_CONNECTORS = ("google_calendar",)
KIND = "meeting_prep"
DEFAULT_LEAD_MINUTES = 30
# A notice is never sent earlier than this before a meeting, whatever the setting says.
MAX_LEAD = timedelta(days=1)

MAX_ATTENDEES = 20
FACTS_PER_ATTENDEE = 3
TOPIC_FACTS = 5
RELATED = 8
PREVIOUS_MEETINGS = 5
OPEN_ACTIONS = 15
# The most recent meetings read to find those with the same people.
SCANNED_MEETINGS = 200
SNIPPET = 240

# What a search query keeps of the text of an event: words, not operators.
_NOT_A_WORD = re.compile(r"[^\w@.'\s]+")
_OPERATORS = {"or", "and", "not"}


def _not_a_meeting() -> ApiError:
    return ApiError(404, "meeting_prep.not_a_meeting", "This item is not a meeting of a calendar")


def is_meeting(item: MemoryItem) -> bool:
    return (
        item.kind is MemoryKind.SOURCE
        and item.item_type == EVENT
        and isinstance(item.meta.get("attendees"), list)
    )


def _query(text: str | None) -> str:
    """Words of untrusted text, for a search: never its quotes, minus signs or operators."""
    words = _NOT_A_WORD.sub(" ", text or "").split()
    return " ".join(word for word in words if word.casefold() not in _OPERATORS)[:200]


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _cited(hit: search.SearchHit) -> PrepSource:
    snippet = "".join(part.text for part in hit.snippet).strip()
    return PrepSource(
        item_id=hit.item_id,
        kind=hit.kind,
        title=hit.title,
        page_id=hit.page_id,
        source_type=hit.source_type,
        item_type=hit.item_type,
        occurred_at=hit.occurred_at,
        snippet=snippet[:SNIPPET] or None,
    )


def _meeting_source(item: MemoryItem) -> PrepSource:
    return PrepSource(
        item_id=item.id,
        kind=item.kind,
        title=item.title,
        page_id=None,
        source_type=item.source_type,
        item_type=item.item_type,
        occurred_at=item.occurred_at,
        snippet=None,
    )


async def _search(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    query: str,
    kinds: tuple[MemoryKind, ...],
    limit: int,
    *,
    match: search.Match = "all",
    skip: Iterable[uuid.UUID] = (),
) -> list[PrepSource]:
    """What the caller can read for a query, never events of a calendar, never ``skip``."""
    if not query:
        return []
    found = await search.search(
        session,
        principal,
        query,
        workspace_ids=[workspace_id],
        filters=search.SearchFilters(kinds=kinds),
        limit=limit + 5,
        match=match,
        # The words come from the event, at its level: they never go to an embedding model.
        lexical_only=True,
    )
    skipped = set(skip)
    hits = [hit for hit in found.hits if hit.item_type != EVENT and hit.item_id not in skipped]
    return [_cited(hit) for hit in hits[:limit]]


def _attendees(item: MemoryItem, reader_email: str | None) -> list[dict[str, Any]]:
    """The people invited, rooms already left out by the connector, without the reader."""
    found = []
    for entry in item.meta.get("attendees") or []:
        if not isinstance(entry, dict):
            continue
        email = (_text(entry.get("email")) or "").lower() or None
        name = _text(entry.get("name"))
        if (email is None and name is None) or (email is not None and email == reader_email):
            continue
        found.append(
            {
                "email": email,
                "name": name,
                "response": _text(entry.get("response")),
                "organizer": entry.get("organizer") is True,
            }
        )
    return found[:MAX_ATTENDEES]


async def _members_by_email(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, emails: set[str]
) -> dict[str, uuid.UUID]:
    if not emails:
        return {}
    known = await people.seen(session, principal, workspace_id)
    found = await session.execute(
        select(func.lower(User.email), User.id)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            permissions.HAS_ACCESS,
            User.kind == UserKind.PERSON,
            func.lower(User.email).in_(emails),
            people.among(User.id, known),
        )
    )
    return dict(found.all())


def _people_of(meeting: MemoryItem) -> set[str]:
    """The participants of a meeting, folded, names and addresses alike."""
    people = meeting.meta.get("participants")
    return {fold(person) for person in people or [] if isinstance(person, str) and person.strip()}


async def _previous_meetings(
    session: AsyncSession, principal: Principal, item: MemoryItem, people: set[str]
) -> list[MemoryItem]:
    """Meetings the caller can read with at least one of ``people``, the most recent first."""
    if not people:
        return []
    meetings = await session.scalars(
        access.readable_items(principal, workspace_id=item.workspace_id)
        .where(MemoryItem.kind == MemoryKind.SOURCE, MemoryItem.item_type == TRANSCRIPT)
        .order_by(MemoryItem.occurred_at.desc(), MemoryItem.id)
        .limit(SCANNED_MEETINGS)
    )
    return [meeting for meeting in meetings if _people_of(meeting) & people][:PREVIOUS_MEETINGS]


def _open_actions(meetings: list[MemoryItem], names: set[str]) -> list[PrepAction]:
    """The action items not checked yet whose owner is one of the attendees (``names``,
    folded)."""
    found: list[PrepAction] = []
    for meeting in meetings:
        cited = _meeting_source(meeting)
        known = names | _people_of(meeting)
        for action in written_actions(meeting.body, known, provider_assignees(meeting)):
            if action.done or action.owner is None or fold(action.owner) not in names:
                continue
            found.append(PrepAction(text=action.text, owner_name=action.owner, meeting=cited))
            if len(found) == OPEN_ACTIONS:
                return found
    return found


async def prep(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> MeetingPrep:
    """The prep of a meeting, from what the caller can read."""
    item = await access.get_readable(session, principal, item_id)
    if not is_meeting(item):
        raise _not_a_meeting()
    meta = item.meta
    reader_email = await session.scalar(
        select(func.lower(User.email)).where(User.id == principal.user_id)
    )
    invited = _attendees(item, reader_email)
    members: dict[str, uuid.UUID] = {}
    # Who the members are is for members: a guest is told names and addresses only.
    if await permissions.get_workspace_access(session, principal, item.workspace_id):
        members = await _members_by_email(
            session,
            principal,
            item.workspace_id,
            {person["email"] for person in invited if person["email"]},
        )
    attendees = []
    for person in invited:
        query = _query(person["name"]) or _query(person["email"])
        facts = await _search(
            session, principal, item.workspace_id, query, (MemoryKind.FACT,), FACTS_PER_ATTENDEE
        )
        attendees.append(
            PrepAttendee(
                **person,
                user_id=members.get(person["email"]) if person["email"] else None,
                facts=facts,
            )
        )
    names = {fold(person["name"]) for person in invited if person["name"]}
    emails = {fold(person["email"]) for person in invited if person["email"]}
    meetings = await _previous_meetings(session, principal, item, names | emails)
    previous = [_meeting_source(meeting) for meeting in meetings]
    topic = _query(item.title)
    facts = await _search(
        session, principal, item.workspace_id, topic, (MemoryKind.FACT,), TOPIC_FACTS, match="any"
    )
    related = await _search(
        session,
        principal,
        item.workspace_id,
        topic,
        (MemoryKind.SOURCE, MemoryKind.PAGE),
        RELATED,
        match="any",
        skip=[item.id, *(meeting.id for meeting in meetings)],
    )
    links = [
        PrepLink(url=link["url"], label=str(link.get("label") or link["url"]))
        for link in meta.get("links") or []
        if isinstance(link, dict)
        and isinstance(link.get("url"), str)
        and link["url"].startswith(("https://", "http://"))
    ]
    conference = _text(meta.get("conference"))
    return MeetingPrep(
        start=_text(meta.get("start")),
        end=_text(meta.get("end")),
        all_day=meta.get("all_day") is True,
        location=_text(meta.get("location")),
        conference=conference if conference and conference.startswith("https://") else None,
        links=links,
        attendees=attendees,
        facts=facts,
        related=related,
        previous_meetings=previous,
        open_actions=_open_actions(meetings, names),
    )


# --- The notice before a meeting --------------------------------------------


def _start_of(meta: dict[str, Any]) -> datetime | None:
    """When a timed meeting starts; None for an all-day event or an unreadable time."""
    start = meta.get("start")
    if meta.get("all_day") is True or not isinstance(start, str) or "T" not in start:
        return None
    try:
        moment = datetime.fromisoformat(start)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _with_others(meta: dict[str, Any]) -> bool:
    """Whether someone else than the owner of the calendar was invited and did not decline."""
    return any(
        isinstance(entry, dict) and not entry.get("self") and entry.get("response") != "declined"
        for entry in meta.get("attendees") or []
    )


def _declined(meta: dict[str, Any]) -> bool:
    return any(
        isinstance(entry, dict) and entry.get("self") and entry.get("response") == "declined"
        for entry in meta.get("attendees") or []
    )


def _lead(config: dict[str, Any]) -> timedelta | None:
    minutes = config.get("prep_minutes", DEFAULT_LEAD_MINUTES)
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
        return None
    return min(timedelta(minutes=minutes), MAX_LEAD)


def notice_id(item_id: uuid.UUID, start: datetime) -> uuid.UUID:
    """One notice per meeting and start time: a meeting moved is announced again."""
    return uuid.uuid5(item_id, start.astimezone(UTC).isoformat())


async def notify_upcoming(session: AsyncSession, now: datetime | None = None) -> int:
    """Tell the owners of personal calendar connections that the prep of a meeting starting
    soon is ready. How many notifications were created."""
    now = now or datetime.now(UTC)
    start = MemoryItem.meta["start"].astext
    rows = await session.execute(
        select(MemoryItem.id, MemoryItem.workspace_id, MemoryItem.meta, Connection.owner_id)
        .join(Connection, Connection.id == MemoryItem.connection_id)
        .where(
            Connection.connector_key.in_(CALENDAR_CONNECTORS),
            Connection.scope == ConnectionScope.PERSONAL,
            Connection.state == ConnectionState.ACTIVE,
            MemoryItem.kind == MemoryKind.SOURCE,
            MemoryItem.item_type == EVENT,
            MemoryItem.trashed_at.is_(None),
            # ISO times in UTC compare as text; the exact time is read below.
            start >= now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            start <= (now + MAX_LEAD).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        .add_columns(Connection.config)
    )
    created = []
    for item_id, workspace_id, meta, owner_id, config in rows:
        begins, lead = _start_of(meta), _lead(config or {})
        if begins is None or lead is None or owner_id is None or begins < now:
            continue
        if begins - lead > now or not _with_others(meta) or _declined(meta):
            continue
        created += await registry.create(
            session,
            registry.Notice(
                kind=KIND,
                workspace_id=workspace_id,
                user_ids=[owner_id],
                source=registry.Ref("memory_item", item_id),
                target=registry.Ref(KIND, notice_id(item_id, begins)),
            ),
        )
    await registry.publish(session, created)
    return len(created)
