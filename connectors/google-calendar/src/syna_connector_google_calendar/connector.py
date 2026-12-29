"""The Google Calendar connector.

The first sync lists the events of each chosen calendar in a window around today (some
days back, more ahead). Later syncs ask only for what changed since the previous one
(``updatedMin``, cancelled events included, which become deletions), plus the days that
entered the window meanwhile. Recurring events are expanded: each occurrence is an item.
An event moved out of the window is no longer among the changes inside it, so the changes
are also asked for without a window, and the events now outside are placed by their time.
"""

from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
from syna_connector_google_common import GoogleClient
from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    Context,
    Estimate,
    Event,
    InvalidConfigurationError,
    ItemDelete,
    ItemEvent,
    ItemUpsert,
    Manifest,
    Resource,
)

from .config import ACCOUNT, CalendarConfig, CalendarSecrets
from .mapping import cancelled, event_item, external_id, skipped, span
from .version import __version__

API = "https://www.googleapis.com/calendar/v3"
#: Read-only access to the calendars and their events: listing the calendars needs more
#: than the events scope alone.
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
PAGE_SIZE = 250
#: Changes are asked for from a little before the previous sync started, so an event saved
#: while it ran is never missed; reading one twice changes nothing.
OVERLAP = timedelta(minutes=5)

type CalendarContext = Context[CalendarConfig, CalendarSecrets]


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class _ChangesExpired(Exception):
    """Google no longer answers for changes that old: the window is listed again."""


class GoogleCalendarConnector(Connector[CalendarConfig, CalendarSecrets]):
    manifest = Manifest(
        key="google_calendar",
        name="Google Calendar",
        description=(
            "Imports the events of your Google Calendar with their attendees, description "
            "and links, so Syna can prepare you for each meeting."
        ),
        version=__version__,
        config_model=CalendarConfig,
        secrets_model=CalendarSecrets,
        capabilities={Capability.PULL, Capability.DISCOVERY},
        discovery_field="calendars",
    )

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._client = GoogleClient("Google Calendar API", (SCOPE,))
        self._now = clock or (lambda: datetime.now(UTC))

    async def check(self, ctx: CalendarContext) -> CheckResult:
        _signed_in(ctx)
        names = []
        for calendar in ctx.config.calendars:
            response = await self._get(
                ctx, f"/calendars/{quote(calendar, safe='')}", {}, allow=(404,)
            )
            if response.status_code == 404:
                return CheckResult.failure(
                    f"There is no calendar '{calendar}' these credentials can read.",
                    fix=(
                        "Copy the calendar ID from Google Calendar, under the settings of the "
                        "calendar, Integrate calendar. With a service account, share the "
                        "calendar with the email of the service account first."
                    ),
                )
            names.append(response.json().get("summary") or calendar)
        config = ctx.config
        return CheckResult.success(
            f"Connected to {', '.join(names)}. Imported: the events from {config.past_days} "
            f"days ago to {config.future_days} days ahead."
        )

    async def discover(self, ctx: CalendarContext) -> list[Resource]:
        _signed_in(ctx)
        found: list[Resource] = []
        token = None
        while True:
            params: dict[str, Any] = {"maxResults": PAGE_SIZE}
            if token:
                params["pageToken"] = token
            page = (await self._get(ctx, "/users/me/calendarList", params)).json()
            for entry in page.get("items") or []:
                found.append(
                    Resource(
                        id="primary" if entry.get("primary") else entry["id"],
                        name=entry.get("summaryOverride") or entry.get("summary") or entry["id"],
                        description="Main calendar" if entry.get("primary") else entry["id"],
                    )
                )
            token = page.get("nextPageToken")
            if not token:
                return found

    async def estimate(self, ctx: CalendarContext) -> Estimate:
        _signed_in(ctx)
        start, end = self._window(ctx.config)
        total = 0
        for calendar in ctx.config.calendars:
            listing = {
                "timeMin": _iso(start),
                "timeMax": _iso(end),
                "fields": "items(id),nextPageToken",
            }
            async for _ in self._events(ctx, calendar, listing):
                total += 1
        return Estimate(items=total, note="Every occurrence of a recurring event counts once.")

    async def pull(self, ctx: CalendarContext) -> AsyncIterator[Event]:
        _signed_in(ctx)
        config = ctx.config
        started = self._now()
        start, end = self._window(config)
        stored = ctx.cursor
        previous = stored.get("calendars")
        for calendar in previous or []:
            if calendar not in config.calendars:
                # A calendar taken out of the connection takes its events with it.
                yield ItemDelete(external_id(calendar, ""), prefix=True)
        incremental = previous == config.calendars and stored.get("updated_min")
        try:
            if incremental:
                async for event in _stored(self._changes(ctx, stored, start, end), stored):
                    yield event
            else:
                raise _ChangesExpired
        except _ChangesExpired:
            for calendar in config.calendars:
                listing = {"timeMin": _iso(start), "timeMax": _iso(end)}
                async for event in _stored(self._items(ctx, calendar, listing), stored):
                    yield event
        yield Checkpoint(
            {
                "calendars": config.calendars,
                "updated_min": _iso(started - OVERLAP),
                "until": _iso(end),
            }
        )

    async def _changes(
        self, ctx: CalendarContext, stored: dict[str, Any], start: datetime, end: datetime
    ) -> AsyncIterator[Event]:
        until = datetime.fromisoformat(stored.get("until") or _iso(end))
        listed = min(until, end)
        for calendar in ctx.config.calendars:
            changed = {
                "timeMin": _iso(start),
                "timeMax": _iso(listed),
                "updatedMin": stored["updated_min"],
                "showDeleted": "true",
            }
            async for event in self._items(ctx, calendar, changed):
                yield event
            moved = self._moved_out(ctx, calendar, stored["updated_min"], start, end, listed)
            async for event in moved:
                yield event
            if end > until:
                # Days that entered the window since the previous sync, whenever their
                # events were last changed.
                entered = {"timeMin": _iso(max(until, start)), "timeMax": _iso(end)}
                async for event in self._items(ctx, calendar, entered):
                    yield event

    async def _moved_out(
        self,
        ctx: CalendarContext,
        calendar: str,
        updated_min: str,
        start: datetime,
        end: datetime,
        listed: datetime,
    ) -> AsyncIterator[Event]:
        """The events changed since the previous sync that now lie outside the window.

        One moved past its end leaves Syna, and comes back with the days that enter the
        window. One moved before its start is updated where it is, as the events that left
        the window stay in Syna. A recurring series is not expanded here: its occurrences
        inside the window are among the changes there, and one moved alone comes as an
        event of its own. A cancelled event leaves Syna unless the changes of the window,
        up to ``listed``, already took it out; Google often keeps no times for one.
        """
        changed = {"updatedMin": updated_min, "showDeleted": "true", "singleEvents": "false"}
        async for event in self._events(ctx, calendar, changed):
            begins, ends = span(event)
            if cancelled(event):
                if begins is None or ends is None or begins >= listed or ends <= start:
                    yield ItemDelete(external_id(calendar, event["id"]))
                continue
            if event.get("recurrence") or begins is None or ends is None:
                continue
            if begins >= end:
                yield ItemDelete(external_id(calendar, event["id"]))
            elif ends <= start and (found := _event_of(calendar, event)):
                yield found

    async def _items(
        self, ctx: CalendarContext, calendar: str, listing: dict[str, Any]
    ) -> AsyncIterator[Event]:
        async for event in self._events(ctx, calendar, listing):
            if found := _event_of(calendar, event):
                yield found

    async def _events(
        self, ctx: CalendarContext, calendar: str, listing: dict[str, Any]
    ) -> AsyncIterator[dict[str, Any]]:
        token = None
        while True:
            params = {"singleEvents": "true", **listing, "maxResults": PAGE_SIZE}
            if token:
                params["pageToken"] = token
            path = f"/calendars/{quote(calendar, safe='')}/events"
            response = await self._get(ctx, path, params, allow=(404, 410))
            if response.status_code == 410:
                raise _ChangesExpired
            if response.status_code == 404:
                raise InvalidConfigurationError(
                    f"There is no calendar '{calendar}' these credentials can read.",
                    fix="Check the calendar IDs of the connection, then retry.",
                )
            page = response.json()
            for event in page.get("items") or []:
                yield event
            token = page.get("nextPageToken")
            if not token:
                return

    def _window(self, config: CalendarConfig) -> tuple[datetime, datetime]:
        now = self._now()
        return now - timedelta(days=config.past_days), now + timedelta(days=config.future_days)

    async def _get(
        self, ctx: CalendarContext, path: str, params: dict[str, Any], **kwargs: Any
    ) -> httpx.Response:
        return await self._client.request(ctx, "GET", f"{API}{path}", params=params, **kwargs)


async def _stored(events: AsyncIterator[Event], cursor: Mapping[str, Any]) -> AsyncIterator[Event]:
    """The events, stored a page at a time. The position moves only at the end of a sync, but
    a long one must show that it is still going, or another would start in its place."""
    count = 0
    async for event in events:
        yield event
        count += 1
        if count % PAGE_SIZE == 0:
            yield Checkpoint(dict(cursor))


def _event_of(calendar: str, event: dict[str, Any]) -> ItemEvent | None:
    if cancelled(event):
        return ItemDelete(external_id(calendar, event["id"]))
    if skipped(event):
        return None
    return ItemUpsert(event_item(calendar, event))


def _signed_in(ctx: CalendarContext) -> None:
    """Syna replaces the ``account`` sign-in with the Google account of the owner of the
    connection: still here, that account cannot be used."""
    if ctx.config.auth == ACCOUNT:
        raise InvalidConfigurationError(
            "This connection uses your Google account in Syna, which cannot be used now.",
            fix=(
                "Open your profile in Syna, connect your Google account and allow access to "
                "your calendar. The account method works for a personal connection only."
            ),
        )
