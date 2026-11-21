"""When a scheduled rule runs next, in the time zone of its workspace."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from syna.automations.schemas import WEEKDAYS, RuleScheduleTrigger


def matches_weekday(trigger: RuleScheduleTrigger, time_zone: str, slot: datetime) -> bool:
    if trigger.every != "weekly":
        return True
    return WEEKDAYS[slot.astimezone(ZoneInfo(time_zone)).weekday()] == trigger.weekday


def next_run_at(trigger: RuleScheduleTrigger, time_zone: str, after: datetime) -> datetime:
    """The first time strictly after ``after`` the schedule fires, in UTC."""
    if trigger.every == "interval":
        assert trigger.interval_minutes is not None
        return after + timedelta(minutes=trigger.interval_minutes)
    assert trigger.time is not None
    zone = ZoneInfo(time_zone)
    local = after.astimezone(zone)
    hour, minute = (int(part) for part in trigger.time.split(":"))
    day = local.date()
    for _ in range(9):
        candidate = datetime.combine(day, time(hour, minute), tzinfo=zone)
        weekday_ok = trigger.every == "daily" or WEEKDAYS[day.weekday()] == trigger.weekday
        if weekday_ok and candidate > local:
            return candidate.astimezone(UTC)
        day += timedelta(days=1)
    raise AssertionError("A weekly schedule fires within eight days")
