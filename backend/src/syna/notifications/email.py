"""Notifications by e-mail, for the people who did not see them in the app.

A notification is sent by e-mail only when, after the delay the person chose
(10 minutes by default), it is still unread and the person is not active in the
app. Everything new about one place (a conversation, a page) in that period
goes in one e-mail. Do-not-disturb hours and a pause postpone the e-mail; nobody
is told twice about the same notification (``Notification.emailed_at``).

What an e-mail says is decided when it is sent, through the access the person
has at that moment: a notification about something they can no longer read is
dropped without a trace, from the subject too. The text of messages and
comments appears only when the workspace allows it and the person chose it
(``syna.notifications.preferences.detail``); otherwise the e-mail says who and
where. Every e-mail links back to the app and carries a signed one-click link
that turns notification e-mails off (``List-Unsubscribe``).
"""

import base64
import hmac
import logging
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, mail, realtime, weblinks
from syna.auth.models import User
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.db import SessionLocal
from syna.notifications import preferences, registry, service
from syna.notifications.models import Notification, NotificationSettings

logger = logging.getLogger("syna.notifications")

EMAIL_TASK = "notifications.send_email"
# Notifications still waiting for their e-mail step after this long are picked up again.
STALE_AFTER = timedelta(minutes=5)
# Older ones are left alone: an e-mail about them would come too late.
FORGOTTEN_AFTER = timedelta(days=2)

# How each kind reads in an e-mail, after the name of who did it.
PHRASES = {
    "mention": "mentioned you",
    "direct_message": "sent you a message",
    "thread_reply": "replied in a thread you follow",
    "message": "posted a message",
    "conversation_added": "added you to the conversation",
    "comment_mention": "mentioned you in a comment",
    "comment_reply": "replied to a comment thread",
    "comment_thread_opened": "opened a comment thread",
    "comment_thread_resolved": "resolved a comment thread",
}


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _key() -> bytes:
    secret = get_settings().secret_key.get_secret_value().encode()
    return hmac.new(secret, b"syna notification e-mails", sha256).digest()


def unsubscribe_token(user_id: uuid.UUID) -> str:
    """A link that turns off the notification e-mails of this person, and nobody else's."""
    signature = hmac.new(_key(), b"email-off:" + user_id.bytes, sha256).digest()
    return f"{_b64encode(user_id.bytes)}.{_b64encode(signature)}"


def user_of_token(token: str) -> uuid.UUID | None:
    try:
        raw_user, raw_signature = token.split(".", 1)
        user_id = uuid.UUID(bytes=_b64decode(raw_user))
        signature = _b64decode(raw_signature)
    except ValueError:
        return None
    expected = hmac.new(_key(), b"email-off:" + user_id.bytes, sha256).digest()
    return user_id if hmac.compare_digest(signature, expected) else None


async def turn_off(session: AsyncSession, token: str) -> bool:
    user_id = user_of_token(token)
    if user_id is None or await session.get(User, user_id) is None:
        return False
    await preferences.update_preferences(
        session,
        user_id,
        preferences.NotificationSettingsUpdate(email_enabled=False),
        principal=None,
    )
    return True


def _base() -> str:
    return get_settings().public_base_url.rstrip("/")


# --- Scheduling -------------------------------------------------------------------


async def _enqueue(
    session: AsyncSession,
    user_id: uuid.UUID,
    source_type: str,
    source_id: uuid.UUID,
    delay: timedelta,
) -> None:
    await jobs.enqueue(
        session,
        EMAIL_TASK,
        user_id=user_id,
        source_type=source_type,
        source_id=source_id,
        delay=max(delay, timedelta(seconds=1)),
        idempotency_key=f"email:{user_id}:{source_type}:{source_id}",
    )


async def _settings_of(
    session: AsyncSession, user_ids: set[uuid.UUID]
) -> dict[uuid.UUID, preferences.NotificationPreferences]:
    rows = await session.scalars(
        select(NotificationSettings).where(NotificationSettings.user_id.in_(user_ids))
    )
    found = {
        row.user_id: preferences.NotificationPreferences.model_validate(row, from_attributes=True)
        for row in rows
    }
    return {
        user_id: found.get(user_id, preferences.NotificationPreferences()) for user_id in user_ids
    }


async def schedule(session: AsyncSession, created: list[Notification]) -> None:
    """The delivery of ``syna.notifications.registry``: an e-mail job per person and place,
    after their delay. Nothing to do is recorded at once."""
    if not created:
        return
    settings = await _settings_of(session, {row.user_id for row in created})
    done: list[uuid.UUID] = []
    planned: set[tuple[uuid.UUID, str, uuid.UUID]] = set()
    for row in created:
        chosen = settings[row.user_id]
        if not mail.configured() or not chosen.email_enabled:
            done.append(row.id)
        else:
            planned.add((row.user_id, row.source_type, row.source_id))
    if done:
        await session.execute(
            update(Notification).where(Notification.id.in_(done)).values(emailed_at=func.now())
        )
    for user_id, source_type, source_id in sorted(planned, key=str):
        delay = timedelta(minutes=settings[user_id].email_delay_minutes)
        await _enqueue(session, user_id, source_type, source_id, delay)


registry.add_delivery(schedule)


async def sweep(session: AsyncSession) -> int:
    """Enqueue again the e-mails whose job was lost."""
    if not mail.configured():
        return 0
    now = func.now()
    rows = (
        await session.execute(
            select(Notification.user_id, Notification.source_type, Notification.source_id)
            .where(
                Notification.emailed_at.is_(None),
                Notification.read_at.is_(None),
                Notification.created_at < now - STALE_AFTER,
                Notification.created_at > now - FORGOTTEN_AFTER,
            )
            .distinct()
            .limit(500)
        )
    ).all()
    for user_id, source_type, source_id in rows:
        await _enqueue(session, user_id, source_type, source_id, timedelta(seconds=1))
    return len(rows)


# --- Sending ------------------------------------------------------------------------


def _subject(actors: list[str], kinds: Counter, place: str | None, count: int) -> str:
    where = f" in {place}" if place else ""
    if count == 1:
        kind = next(iter(kinds))
        return f"{actors[0] if actors else 'Someone'} {PHRASES.get(kind, 'notified you')}{where}"
    return f"{count} new notifications{where}"


async def send_email(user_id: uuid.UUID, source_type: str, source_id: uuid.UUID) -> None:
    """The task: one e-mail about one place, if it is still needed. Safe to run twice."""
    async with SessionLocal() as session:
        sent = await _send(session, user_id, source_type, source_id)
        await session.commit()
    if sent:
        logger.info("Sent a notification e-mail (%d notification(s))", sent)


async def _send(
    session: AsyncSession, user_id: uuid.UUID, source_type: str, source_id: uuid.UUID
) -> int:
    pending = list(
        await session.scalars(
            select(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.source_type == source_type,
                Notification.source_id == source_id,
                Notification.emailed_at.is_(None),
                Notification.read_at.is_(None),
            )
            .order_by(Notification.created_at, Notification.id)
            .with_for_update(skip_locked=True)
        )
    )
    if not pending:
        return 0

    async def close(rows: list[Notification]) -> None:
        await session.execute(
            update(Notification)
            .where(Notification.id.in_([row.id for row in rows]))
            .values(emailed_at=func.now())
        )

    user = await session.get(User, user_id)
    chosen = await preferences.get_preferences(session, user_id)
    if (
        user is None
        or not user.is_active
        or not mail.configured()
        or not mail.deliverable(user.email)
        or not chosen.email_enabled
    ):
        await close(pending)
        return 0
    now = datetime.now(UTC)
    due = pending[0].created_at + timedelta(minutes=chosen.email_delay_minutes)
    held = preferences.held_until(chosen, now)
    if due > now or held is not None:
        await _enqueue(session, user_id, source_type, source_id, max(due, held or due) - now)
        return 0
    if (await realtime.presence_of(session, [user_id], by_hand=False))[user_id] == "online":
        # They are in the app: the notification is there for them.
        await close(pending)
        return 0
    principal = await principal_of_user(session, user_id)
    shown = await service.render(session, principal, pending)
    visible = [row for row in pending if row.id in shown]
    if not visible:
        await close(pending)
        return 0
    detail = await preferences.detail(session, chosen, visible[0].workspace_id)
    names = dict(
        (
            await session.execute(
                select(User.id, User.name).where(
                    User.id.in_({row.actor_id for row in visible if row.actor_id})
                )
            )
        ).all()
    )
    place = shown[visible[-1].id].place
    actors = list(dict.fromkeys(names[row.actor_id] for row in visible if row.actor_id in names))
    kinds = Counter(row.kind for row in visible)
    lines = []
    for row in visible:
        who = names.get(row.actor_id, "Someone")
        line = f"{who} {PHRASES.get(row.kind, 'notified you')}"
        excerpt = shown[row.id].excerpt
        if detail == "full" and excerpt:
            line += f":\n{excerpt}"
        lines.append(line)
    if detail == "summary":
        lines.append("Open Syna to read it.")
    token = unsubscribe_token(user_id)
    email = mail.compose(
        user.email,
        _subject(actors, kinds, place, len(visible)),
        title=place or "Syna",
        paragraphs=lines,
        action=("Open in Syna", weblinks.absolute(shown[visible[-1].id].path)),
        footer="You receive this because you did not read these notifications in Syna.",
        footer_links=[
            (
                "Turn off notification e-mails",
                weblinks.absolute(weblinks.email_unsubscribe(token)),
            )
        ],
        headers={
            "List-Unsubscribe": (
                f"<{_base()}/api/v1/notifications/email/unsubscribe?token={token}>"
            ),
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )
    await mail.send(email)
    await close(pending)
    return len(visible)
