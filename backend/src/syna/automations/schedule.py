"""When a scheduled rule runs next, in the time zone of its workspace."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from syna.automations.schemas import WEEKDAYS, RuleScheduleTrigger


def _wall_time(trigger: RuleScheduleTrigger) -> time:
    assert trigger.time is not None
    hour, minute = map(int, trigger.time.split(":"))
    return time(hour, minute)


def matches_weekly_slot(trigger: RuleScheduleTrigger, time_zone: str, slot: datetime) -> bool:
    if trigger.every != "weekly":
        return True
    if slot.tzinfo is None:
        return False
    zone = ZoneInfo(time_zone)
    day = slot.astimezone(zone).date()
    if WEEKDAYS[day.weekday()] != trigger.weekday:
        return False
    occurrence = datetime.combine(day, _wall_time(trigger), zone)
    return occurrence.astimezone(UTC) == slot.astimezone(UTC)


def next_run_at(trigger: RuleScheduleTrigger, time_zone: str, after: datetime) -> datetime:
    """The first time strictly after ``after`` the schedule fires, in UTC."""
    if trigger.every == "interval":
        assert trigger.interval_minutes is not None
        return after + timedelta(minutes=trigger.interval_minutes)
    zone = ZoneInfo(time_zone)
    local = after.astimezone(zone)
    at = _wall_time(trigger)
    day = local.date()
    for _ in range(9):
        candidate = datetime.combine(day, at, zone).astimezone(UTC)
        weekday_ok = trigger.every == "daily" or WEEKDAYS[day.weekday()] == trigger.weekday
        if weekday_ok and candidate > after:
            return candidate
        day += timedelta(days=1)
    raise AssertionError("A weekly schedule fires within eight days")
