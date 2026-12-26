"""The last day of an access: a date in the time zone of the workspace, saved as the midnight
that closes it."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import status

from syna.errors import ApiError
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings


def zone_of(workspace: Workspace) -> ZoneInfo:
    return ZoneInfo(get_settings(workspace).time_zone)


def last_day(ends_at: datetime | None, zone: ZoneInfo) -> date | None:
    if ends_at is None:
        return None
    return (ends_at.astimezone(zone) - timedelta(microseconds=1)).date()


def end_of(ends_on: date | None, zone: ZoneInfo, *, now: datetime | None = None) -> datetime | None:
    """The instant an access that lasts through ``ends_on`` ends."""
    if ends_on is None:
        return None
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    if ends_on < today or ends_on > today + timedelta(days=3660):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "access.invalid_end",
            "The last day is today or later, within ten years",
        )
    midnight = datetime.combine(ends_on + timedelta(days=1), time(), tzinfo=zone)
    return midnight.astimezone(UTC)


def moved(current: datetime | None, ends_on: date | None, zone: ZoneInfo) -> datetime | None:
    """The end for ``ends_on``: the one there is when it already falls on that day, also after
    the workspace took another time zone."""
    if current is not None and last_day(current, zone) == ends_on:
        return current
    return end_of(ends_on, zone)
