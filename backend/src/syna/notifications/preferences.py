"""What a person chose about being notified outside the app, and what a workspace allows.

Per conversation (notify level, mute) and per thread (follow) the choices live
in messaging. Here, per person: e-mail on or off with a delay, push on or off,
do-not-disturb hours in a time zone, a pause, and whether e-mails and push
notifications carry the text of messages and comments.

That last choice is bounded by each workspace (``syna.workspaces.settings``):
``notification_text`` is the default (``summary``: who and where, no text) and
``notification_text_limit`` the ceiling nobody exceeds, so an admin can
guarantee that no text of the workspace leaves the server.
"""

import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from fastapi import status
from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.principal import Principal
from syna.errors import ApiError
from syna.notifications import keywords as words
from syna.notifications.models import NotificationSettings
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import Workspace

Detail = Literal["summary", "full"]

MAX_EMAIL_DELAY_MINUTES = 24 * 60


class NotificationPreferences(BaseModel):
    email_enabled: bool = True
    email_delay_minutes: int = Field(default=10, ge=1, le=MAX_EMAIL_DELAY_MINUTES)
    push_enabled: bool = True
    message_text: Detail | None = Field(
        default=None,
        description="Whether e-mails and push notifications carry the text: `summary` (who "
        "and where), `full`, or null for the default of each workspace, which may also "
        "forbid it.",
    )
    quiet_from: time | None = Field(
        default=None, description="Do not disturb every day from this time (in `time_zone`)."
    )
    quiet_until: time | None = Field(
        default=None, description="Until this time; may be the day after."
    )
    time_zone: str = "UTC"
    paused_until: datetime | None = Field(
        default=None, description="Nothing is sent by e-mail or push until then."
    )
    keywords: list[str] = Field(
        default_factory=list,
        description="Words that notify the person when a message of a conversation they are in "
        "holds one: whole words, in any case, with or without accents.",
    )
    briefing_enabled: bool = Field(default=True, description="Show the briefing on Home.")
    briefing_hidden_projects: list[uuid.UUID] = Field(
        default_factory=list,
        description="Projects the briefing leaves out; any other project it covers.",
    )


class NotificationSettingsOut(NotificationPreferences):
    email_available: bool = Field(description="Whether this instance sends e-mails.")
    push_available: bool = Field(description="Whether this instance sends push notifications.")


class NotificationSettingsUpdate(BaseModel):
    """The fields present change; ``null`` clears the do-not-disturb hours or the pause."""

    email_enabled: bool | None = None
    email_delay_minutes: int | None = Field(default=None, ge=1, le=MAX_EMAIL_DELAY_MINUTES)
    push_enabled: bool | None = None
    message_text: Detail | None = None
    quiet_from: time | None = None
    quiet_until: time | None = None
    time_zone: str | None = Field(default=None, max_length=64)
    paused_until: AwareDatetime | None = None
    keywords: list[str] | None = Field(default=None, max_length=words.MAX_KEYWORDS)
    briefing_enabled: bool | None = None
    briefing_hidden_projects: list[uuid.UUID] | None = Field(default=None, max_length=1000)

    @field_validator("time_zone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("Unknown time zone")
        return value

    @field_validator("keywords")
    @classmethod
    def _whole_words(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else words.clean(value)


async def get_preferences(session: AsyncSession, user_id: uuid.UUID) -> NotificationPreferences:
    row = await session.scalar(
        select(NotificationSettings)
        .where(NotificationSettings.user_id == user_id)
        # What was written since this session last read it, by another one or by a
        # statement of its own.
        .execution_options(populate_existing=True)
    )
    if row is None:
        return NotificationPreferences()
    return NotificationPreferences.model_validate(row, from_attributes=True)


async def chosen_time_zone(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    """The time zone the person chose for their notifications, UTC too; None: none yet."""
    return await session.scalar(
        select(NotificationSettings.time_zone).where(
            NotificationSettings.user_id == user_id, NotificationSettings.time_zone_chosen
        )
    )


# A person at a browser only: what decides whether text leaves the server towards a
# device, the pause, which decides who is interrupted and is shown to others, and the
# projects the briefing leaves out and the words followed, which span every workspace.
SESSION_ONLY = frozenset(
    {"push_enabled", "message_text", "paused_until", "briefing_hidden_projects", "keywords"}
)


async def shown_to(
    session: AsyncSession, principal: Principal, found: NotificationPreferences
) -> NotificationPreferences:
    """The person's choices as the caller sees them: among the projects left out of the
    briefing, only those the caller reaches now, a browser session as a token. The words
    followed are of every workspace: a token limited to one or to projects sees none."""
    if principal.workspace_id is not None or principal.project_ids is not None:
        found = found.model_copy(update={"keywords": []})
    if not found.briefing_hidden_projects:
        return found
    scope = permissions.access_scope(principal).subquery()
    reached = set(await session.scalars(select(scope.c.project_id)))
    kept = [project for project in found.briefing_hidden_projects if project in reached]
    return found.model_copy(update={"briefing_hidden_projects": kept})


async def update_preferences(
    session: AsyncSession,
    user_id: uuid.UUID,
    patch: NotificationSettingsUpdate,
    *,
    principal: Principal | None,
) -> NotificationPreferences:
    """``principal``: the caller, None for the server itself (the unsubscribe link), which
    never changes :data:`SESSION_ONLY`. Only the fields present are written, so a change
    made meanwhile by another request stays; the settings returned are those stored."""
    current = await get_preferences(session, user_id)
    changes = patch.model_dump(exclude_unset=True)
    if changes.keys() & SESSION_ONLY:
        if principal is None:
            raise RuntimeError("Only a person changes what their devices receive")
        permissions.ensure_browser_session(principal)
    for name in (
        "email_enabled",
        "email_delay_minutes",
        "push_enabled",
        "time_zone",
        "keywords",
        "briefing_enabled",
        "briefing_hidden_projects",
    ):
        if name in changes and changes[name] is None:
            del changes[name]
    updated = current.model_copy(update=changes)
    if (updated.quiet_from is None) != (updated.quiet_until is None):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "notification_settings.quiet_hours_incomplete",
            "Do-not-disturb hours need a start and an end",
        )
    values = updated.model_dump()
    chosen = {"time_zone_chosen": True} if "time_zone" in changes else {}
    written = insert(NotificationSettings).values(user_id=user_id, **values, **chosen)
    changed = {name: values[name] for name in changes} | chosen
    if changed:
        written = written.on_conflict_do_update(
            index_elements=[NotificationSettings.user_id], set_=changed
        )
    else:
        written = written.on_conflict_do_nothing()
    await session.execute(written)
    return await get_preferences(session, user_id)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def held_until(
    preferences: NotificationPreferences, now: datetime | None = None
) -> datetime | None:
    """When the person may be disturbed again, if they may not be now (pause, quiet hours)."""
    now = now or datetime.now(UTC)
    held = None
    if preferences.paused_until is not None and preferences.paused_until > now:
        held = preferences.paused_until
    start, end = preferences.quiet_from, preferences.quiet_until
    if start is not None and end is not None and start != end:
        local = now.astimezone(_zone(preferences.time_zone))
        clock = local.time().replace(tzinfo=None)
        quiet = start <= clock < end if start < end else clock >= start or clock < end
        if quiet:
            until = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
            if until <= local:
                until += timedelta(days=1)
            until = until.astimezone(UTC)
            held = until if held is None else max(held, until)
    return held


async def detail(
    session: AsyncSession, preferences: NotificationPreferences, workspace_id: uuid.UUID
) -> Detail:
    """How much of a message an e-mail or a push may carry for this person and workspace."""
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        return "summary"
    settings = workspace_settings.get_settings(workspace)
    wanted = preferences.message_text or settings.notification_text
    if settings.notification_text_limit == "summary":
        return "summary"
    return wanted
