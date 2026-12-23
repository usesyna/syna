"""Dates written in the text of a page, and the reminders some of them ask for.

``dateMention {date, remind}`` holds a day (``2026-12-24``) or a moment with its time zone
(``2026-12-24T09:00+01:00``) and, with a moment, the id of the person to remind when it
comes. The reminders are derived from the stored content on the debounced pass of
``syna.pages.mirror``: changing or deleting the date in the text changes or cancels them.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.pages import document
from syna.pages.models import Page, PageDateReminder

__all__ = ["ADDRESS", "address", "attrs_of", "label", "notify_due", "replace"]

# A page with more reminders keeps the first ones: the content is written by clients.
MAX_REMINDERS = 200
# A date that passed while the page waited for its pass still reminds.
LATE = timedelta(minutes=10)
DUE_BATCH = 200

_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_DATE = re.compile(
    rf"{_DAY}(?:T[0-9]{{2}}:[0-9]{{2}}(?::[0-9]{{2}}(?:\.[0-9]{{1,6}})?)?(?:Z|[+-][0-9]{{2}}:[0-9]{{2}}))?"
)
ADDRESS = re.compile(rf"syna://date/({_DATE.pattern})(?:\?remind=([0-9a-fA-F-]{{36}}))?")


def _moment(value: Any) -> datetime | None:
    """The date as a moment (a day starts at midnight UTC), or None when it is not one."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    try:
        found = datetime.fromisoformat(value)
        return found if found.tzinfo else found.replace(tzinfo=UTC)
    except ValueError:
        return None


def _person(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None


def label(value: Any) -> str:
    """The date as plain text: ``2026-12-24`` or ``2026-12-24 09:00``, in its own time zone."""
    if _moment(value) is None:
        return ""
    return value[:10] if "T" not in value else f"{value[:10]} {value[11:16]}"


def address(attrs: dict[str, Any]) -> str | None:
    """The ``syna://date/`` address of a date, as agents read it and write it back."""
    date, person = attrs.get("date"), _person(attrs.get("remind"))
    if _moment(date) is None:
        return None
    return f"syna://date/{date}" + (f"?remind={person}" if person and "T" in date else "")


def attrs_of(target: str) -> dict[str, str] | None:
    """The attributes of the date an address stands for. A day alone reminds nobody."""
    match = ADDRESS.fullmatch(target.strip())
    if match is None or _moment(match[1]) is None:
        return None
    person = _person(match[2]) if "T" in match[1] else None
    return {"date": match[1], "remind": str(person) if person else ""}


def _reminders(snapshot: dict[str, Any] | None) -> set[tuple[uuid.UUID, datetime]]:
    found: set[tuple[uuid.UUID, datetime]] = set()
    for node in document.nodes(snapshot):
        if node.get("type") != document.DATE_MENTION:
            continue
        attrs = node.get("attrs") or {}
        person, due = _person(attrs.get("remind")), _moment(attrs.get("date"))
        if person is not None and due is not None and "T" in attrs["date"]:
            found.add((person, due.astimezone(UTC)))
        if len(found) >= MAX_REMINDERS:
            break
    return found


async def replace(
    session: AsyncSession, page_id: uuid.UUID, snapshot: dict[str, Any] | None
) -> None:
    """Make the pending reminders of a page equal to the ones its content asks for."""
    stored = {
        (row.user_id, row.due_at.astimezone(UTC)): row.id
        for row in await session.scalars(
            select(PageDateReminder).where(PageDateReminder.page_id == page_id)
        )
    }
    earliest = datetime.now(UTC) - LATE
    wanted = {(person, due) for person, due in _reminders(snapshot) if due > earliest}
    if gone := [id for key, id in stored.items() if key not in wanted]:
        await session.execute(delete(PageDateReminder).where(PageDateReminder.id.in_(gone)))
    new = wanted - set(stored)
    if not new:
        return
    people = set(
        await session.scalars(select(User.id).where(User.id.in_({person for person, _ in new})))
    )
    values = [
        {"page_id": page_id, "user_id": person, "due_at": due}
        for person, due in sorted(new)
        if person in people
    ]
    if values:
        await session.execute(insert(PageDateReminder).values(values).on_conflict_do_nothing())


async def notify_due(session: AsyncSession) -> int:
    """Notify the people whose date has come, while they can still read the page."""
    # Imported here: the notification centre imports the page service through its sources.
    from syna.notifications import registry

    due = (
        await session.execute(
            select(PageDateReminder, Page.workspace_id)
            .join(Page, Page.id == PageDateReminder.page_id)
            .where(PageDateReminder.due_at <= func.now())
            .order_by(PageDateReminder.due_at, PageDateReminder.id)
            .limit(DUE_BATCH)
            .with_for_update(of=PageDateReminder, skip_locked=True)
        )
    ).all()
    for reminder, workspace_id in due:
        moment = reminder.due_at.astimezone(UTC).isoformat()
        created = await registry.create(
            session,
            registry.Notice(
                kind="page_date",
                workspace_id=workspace_id,
                user_ids=[reminder.user_id],
                source=registry.Ref("page", reminder.page_id),
                # The same for the same date: written again just after, it does not repeat.
                target=registry.Ref("page_date", uuid.uuid5(reminder.page_id, moment)),
            ),
        )
        await session.delete(reminder)
        await registry.publish(session, created)
    return len(due)
