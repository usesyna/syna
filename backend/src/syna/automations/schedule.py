"""When a scheduled rule runs next, in the time zone of its workspace."""

import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from syna.automations.schemas import WEEKDAYS, RuleDefinition, RuleScheduleTrigger

# Shared with the scheduler's search for existing rules that need a daily refresh.
_RELATIVE_TERMS = (
    r"next|upcoming|today|tomorrow|yesterday|this (week|month|year)|"
    r"last (week|month|year)|prossim[oaie]|oggi|domani|ieri|"
    r"quest[oa] (settimana|mese|anno)|scors[oaie]"
)
RELATIVE_INSTRUCTION_SQL = rf"\m({_RELATIVE_TERMS})\M"


def refresh_schedule(definition: RuleDefinition) -> RuleScheduleTrigger | None:
    trigger = definition.trigger
    action = definition.action
    if action.type == "living_block" and re.search(
        rf"\b({_RELATIVE_TERMS})\b", action.instruction, re.IGNORECASE
    ):
        if trigger.type == "schedule":
            if trigger.every == "daily" or (
                trigger.every == "interval" and (trigger.interval_minutes or 0) <= 1440
            ):
                return trigger
            if trigger.every == "weekly":
                return RuleScheduleTrigger(every="daily", time=trigger.time)
        return RuleScheduleTrigger(every="daily", time="07:00")
    return trigger if trigger.type == "schedule" else None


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
