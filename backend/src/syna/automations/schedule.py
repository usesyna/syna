"""When a scheduled rule runs next, in the time zone of its workspace."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from syna.automations.schemas import WEEKDAYS, RuleScheduleTrigger


def _occurrence_on(day: date, trigger: RuleScheduleTrigger, zone: ZoneInfo) -> datetime | None:
    if trigger.every == "weekly" and WEEKDAYS[day.weekday()] != trigger.weekday:
        return None
    assert trigger.time is not None
    hour, minute = map(int, trigger.time.split(":"))
    # The first occurrence in a fold runs once. In a gap it moves the time forward,
    # possibly into the following local date.
    return datetime.combine(day, time(hour, minute), zone).astimezone(UTC)


def matches_slot(
    trigger: RuleScheduleTrigger, time_zone: str, slot: datetime, next_slot: datetime | None = None
) -> bool:
    if slot.tzinfo is None:
        return False
    if trigger.every == "interval":
        if next_slot is None or slot >= next_slot:
            return False
        interval = next_run_at(trigger, time_zone, slot) - slot
        return (next_slot - slot) % interval == timedelta(0)
    slot = slot.astimezone(UTC)
    return next_run_at(trigger, time_zone, slot - timedelta(microseconds=1)) == slot


def next_run_at(trigger: RuleScheduleTrigger, time_zone: str, after: datetime) -> datetime:
    """The first time strictly after ``after`` the schedule fires, in UTC."""
    if trigger.every == "interval":
        assert trigger.interval_minutes is not None
        return after + timedelta(minutes=trigger.interval_minutes)
    zone = ZoneInfo(time_zone)
    day = after.astimezone(zone).date() - timedelta(days=1)
    for _ in range(9):
        candidate = _occurrence_on(day, trigger, zone)
        if candidate is not None and candidate > after:
            return candidate
        day += timedelta(days=1)
    raise AssertionError("A weekly schedule fires within eight days")
