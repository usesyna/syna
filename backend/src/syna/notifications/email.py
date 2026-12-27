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
that turns notification e-mails off (``List-Unsubscribe``). They are written in the
language of the person (English or Italian; English when they follow the browser).
"""

import base64
import hmac
import logging
import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, literal, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import jobs, mail, permissions, realtime, weblinks
from syna.auth.models import User
from syna.auth.principal import Principal
from syna.config import get_settings
from syna.db import SessionLocal
from syna.notifications import preferences, registry, service
from syna.notifications.models import Notification, NotificationSettings
from syna.workspaces import people
from syna.workspaces.models import Workspace

logger = logging.getLogger("syna.notifications")

EMAIL_TASK = "notifications.send_email"
# Notifications still waiting for their e-mail step after this long are picked up again.
STALE_AFTER = timedelta(minutes=5)
# Older ones are left alone: an e-mail about them would come too late.
FORGOTTEN_AFTER = timedelta(days=2)

# How each kind reads in an e-mail, after the name of who did it, and every other string of
# the e-mails, by language (``syna.mail.LANGUAGES``).
PHRASES = {
    "en": {
        "mention": "mentioned you",
        "direct_message": "sent you a message",
        "thread_reply": "replied in a thread you follow",
        "message": "posted a message",
        "keyword": "wrote a word you follow",
        "conversation_added": "added you to the conversation",
        "comment_mention": "mentioned you in a comment",
        "comment_reply": "replied to a comment thread",
        "page_made_private": "made a page you authored private",
        "comment_thread_opened": "opened a comment thread",
        "comment_thread_resolved": "resolved a comment thread",
        "claude_code_tasks": "reported new tasks from Claude Code",
        "database_form_submission": "submitted a form",
        "page_verification_expired": "needs to be verified again",
        "assigned_row_due": "is due",
        "page_date": "has a date you asked to be reminded of",
        "meeting_prep": "starts soon: its prep is ready",
        "automation_paused": "stopped and needs you",
        "invited_assignments": "waiting for you",
        "invited_mentions": "where you were mentioned before you joined",
        "access_end": "ends in a few days",
        "group_full": "joined, but there was no place left",
        "access_requested": "asks to open something you look after",
        "content_reported": "reported something to you",
        "access_review": "waits for you to say who keeps their access",
        "access_review_ended": "ended: see how it went",
        "access_given": "is open to you now",
    },
    "it": {
        "mention": "ti ha menzionato",
        "direct_message": "ti ha inviato un messaggio",
        "thread_reply": "ha risposto in un thread che segui",
        "message": "ha scritto un messaggio",
        "keyword": "ha scritto una parola che segui",
        "conversation_added": "ti ha aggiunto alla conversazione",
        "comment_mention": "ti ha menzionato in un commento",
        "comment_reply": "ha risposto a un thread di commenti",
        "page_made_private": "ha reso privata una pagina che hai scritto",
        "comment_thread_opened": "ha aperto un thread di commenti",
        "comment_thread_resolved": "ha risolto un thread di commenti",
        "claude_code_tasks": "ha segnalato nuove attività da Claude Code",
        "database_form_submission": "ha inviato una risposta al modulo",
        "page_verification_expired": "va verificata di nuovo",
        "assigned_row_due": "è in scadenza",
        "page_date": "contiene una data di cui volevi un promemoria",
        "meeting_prep": "inizia a breve: la preparazione è pronta",
        "automation_paused": "si è fermata e ha bisogno di te",
        "invited_assignments": "in attesa di te",
        "invited_mentions": "in cui ti hanno menzionato prima del tuo ingresso",
        "access_end": "finisce tra pochi giorni",
        "group_full": "ha accettato l'invito, ma non c'era più posto",
        "access_requested": "chiede di aprire una cosa di cui ti occupi",
        "content_reported": "ti ha segnalato qualcosa",
        "access_review": "aspetta che tu dica chi mantiene l'accesso",
        "access_review_ended": "è finita: guarda com'è andata",
        "access_given": "ora si apre anche a te",
    },
}

_TEXT = {
    "en": {
        "someone": "Someone",
        "page_verification": "Page verification expired",
        "page_date": "Reminder",
        "database_form_submission": "New form response",
        "the_page": "The page",
        "the_task": "Your task",
        "the_automation": "Your automation",
        "automation_paused": "An automation stopped",
        "your_access": "Your access",
        "access_of": "The access of {person}",
        "access_end": "An access is about to end",
        "access_given": "You can now open what you asked for",
        "access_given_named": "You can now open “{place}”",
        "asked_for": "What you asked for",
        "access_review": "Check who should keep their access",
        "access_review_ended": "The review of who has access ended",
        "the_review": "Review of who has access",
        "access_requested_named": "{who} asks to open “{place}”",
        "the_meeting": "Your meeting",
        "assigned_row_due": "Task due",
        "assigned_one": "You have 1 thing assigned",
        "assigned_many": "You have {count} things assigned",
        "mentioned_one": "You were mentioned in 1 place before you joined",
        "mentioned_many": "You were mentioned in {count} places before you joined",
        "and_mentioned_one": "{lead}, and were mentioned in 1 place",
        "and_mentioned_many": "{lead}, and were mentioned in {count} places",
        "places_one": "1 place",
        "places_many": "{count} places",
        "open_mentions": "See where →",
        "things_one": "1 thing",
        "things_many": "{count} things",
        "open_tasks": "Open My tasks →",
        "task_due_named": "“{place}” is due",
        "meeting_prep": "Your meeting prep is ready",
        "meeting_prep_named": "Prep for “{place}” is ready",
        "default_phrase": "notified you",
        "in": " in {place}",
        "title_many": "{count} updates are waiting for you",
        "subtitle": "In {place}.",
        "subtitle_since": "In {place}, since {time}.",
        "subject_more_one": "{lead}, and 1 more update",
        "subject_more": "{lead}, and {count} more updates",
        "open": "Open {place}",
        "open_conversation": "Open the conversation",
        "reply": "Reply",
        "thread": "Open the thread",
        "summary_note": "The text is not in this e-mail: open it in Syna to read it.",
        "footer": "We only write when something stays unread for {minutes}.",
        "minute": "{count} minute",
        "minutes": "{count} minutes",
        "centre": "All notifications",
        "preferences": "Preferences",
        "off": "Turn off e-mails",
    },
    "it": {
        "someone": "Qualcuno",
        "page_verification": "Verifica della pagina scaduta",
        "page_date": "Promemoria",
        "database_form_submission": "Nuova risposta al modulo",
        "the_page": "La pagina",
        "the_task": "La tua attività",
        "the_automation": "La tua automazione",
        "automation_paused": "Automazione ferma",
        "your_access": "Il tuo accesso",
        "access_of": "L'accesso di {person}",
        "access_end": "Un accesso sta per finire",
        "access_given": "Ora puoi aprire quello che hai chiesto",
        "access_given_named": "Ora puoi aprire “{place}”",
        "asked_for": "Quello che hai chiesto",
        "access_review": "Controlla chi deve mantenere l'accesso",
        "access_review_ended": "La revisione degli accessi è finita",
        "the_review": "Revisione degli accessi",
        "access_requested_named": "{who} chiede di aprire “{place}”",
        "the_meeting": "La tua riunione",
        "assigned_row_due": "Attività in scadenza",
        "assigned_one": "Hai 1 cosa assegnata",
        "assigned_many": "Hai {count} cose assegnate",
        "mentioned_one": "Ti hanno menzionato in 1 posto prima del tuo ingresso",
        "mentioned_many": "Ti hanno menzionato in {count} posti prima del tuo ingresso",
        "and_mentioned_one": "{lead} e ti hanno menzionato in 1 posto",
        "and_mentioned_many": "{lead} e ti hanno menzionato in {count} posti",
        "places_one": "1 posto",
        "places_many": "{count} posti",
        "open_mentions": "Vedi dove →",
        "things_one": "1 cosa",
        "things_many": "{count} cose",
        "open_tasks": "Apri le mie attività →",
        "task_due_named": "“{place}” è in scadenza",
        "meeting_prep": "La preparazione della riunione è pronta",
        "meeting_prep_named": "La preparazione di “{place}” è pronta",
        "default_phrase": "ti ha notificato",
        "in": " in {place}",
        "title_many": "Ti aspettano {count} novità",
        "subtitle": "In {place}.",
        "subtitle_since": "In {place}, dalle {time}.",
        "subject_more_one": "{lead}, e un'altra novità",
        "subject_more": "{lead}, e altre {count} novità",
        "open": "Apri {place}",
        "open_conversation": "Apri la conversazione",
        "reply": "Rispondi",
        "thread": "Apri il thread",
        "summary_note": "Il testo non è in questa email: aprila in Syna per leggerlo.",
        "footer": "Ti scriviamo solo quando qualcosa resta non letto per {minutes}.",
        "minute": "{count} minuto",
        "minutes": "{count} minuti",
        "centre": "Tutte le notifiche",
        "preferences": "Preferenze",
        "off": "Disattiva le email",
    },
}

# The kinds told by a thing, not by a person: its name and the mark drawn for it.
_THINGS = {
    "assigned_row_due": ("the_task", "✓"),
    "page_verification_expired": ("the_page", "¶"),
    "page_date": ("the_page", "¶"),
    "automation_paused": ("the_automation", "!"),
    "meeting_prep": ("the_meeting", "◷"),
    "access_given": ("asked_for", "✓"),
    "access_review": ("the_review", "✓"),
    "access_review_ended": ("the_review", "✓"),
}

# The link of an item: to reply where it was said, or to open the thread. Other kinds have none.
_REPLY_KINDS = {"mention", "direct_message", "message", "keyword", "comment_mention"}
_THREAD_KINDS = {"thread_reply", "comment_reply", "comment_thread_opened"}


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


def _source_tenancies():
    return union_all(
        *(
            source.tenancy().add_columns(literal(source.name).label("source_type"))
            for source in registry.sources()
        )
    ).subquery()


async def resume_pending(
    session: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID | None
) -> None:
    """Requeue pending mail for the sources that became active again."""
    sources = _source_tenancies()
    tenancies = _notification_tenancies(sources)
    restored = tenancies.where(sources.c.workspace_id == workspace_id)
    if project_id is not None:
        restored = restored.where(sources.c.project_id == project_id)
    stmt = (
        select(Notification.user_id, Notification.source_id, Notification.source_type)
        .where(
            Notification.emailed_at.is_(None),
            Notification.read_at.is_(None),
            permissions.active_workspace(Notification.workspace_id),
            restored.exists(),
            ~tenancies.where(
                ~permissions.active_tenancy(sources.c.workspace_id, sources.c.project_id)
            ).exists(),
        )
        .distinct()
    )
    for user_id, source_id, source_type in (await session.execute(stmt)).all():
        await _enqueue(session, user_id, source_type, source_id, timedelta(seconds=1))


def _notification_tenancies(sources):
    return select(sources.c.id).where(
        sources.c.source_type == Notification.source_type,
        sources.c.id == Notification.source_id,
    )


async def sweep(session: AsyncSession) -> int:
    """Enqueue again the e-mails whose job was lost."""
    if not mail.configured():
        return 0
    now = func.now()
    sources = _source_tenancies()
    rows = (
        await session.execute(
            select(Notification.user_id, Notification.source_type, Notification.source_id)
            .where(
                Notification.emailed_at.is_(None),
                Notification.read_at.is_(None),
                Notification.created_at < now - STALE_AFTER,
                Notification.created_at > now - FORGOTTEN_AFTER,
                permissions.active_workspace(Notification.workspace_id),
                ~_notification_tenancies(sources)
                .where(
                    ~permissions.active_tenancy(sources.c.workspace_id, sources.c.project_id),
                )
                .exists(),
            )
            .distinct()
            .limit(500)
        )
    ).all()
    for user_id, source_type, source_id in rows:
        await _enqueue(session, user_id, source_type, source_id, timedelta(seconds=1))
    return len(rows)


# --- Sending ------------------------------------------------------------------------


def _subject(
    language: str,
    who: str,
    kind: str,
    place: str | None,
    count: int,
    things: int | None = None,
    mentions: int = 0,
) -> str:
    """``Giulia ti ha menzionato in #lancio``, with ``, e altre 2 novità`` when there are more."""
    text = _TEXT[language]
    first = who.split()[0] if who.split() else who
    lead = headline(language, first, kind, place, things, mentions)
    if count == 1:
        return lead
    more = "subject_more_one" if count == 2 else "subject_more"
    return text[more].format(lead=lead, count=count - 1)


def _phrase(language: str, kind: str) -> str:
    return PHRASES[language].get(kind, _TEXT[language]["default_phrase"])


def _counted(language: str, text: str, count: int | None, **values: str) -> str:
    found = _TEXT[language][f"{text}_one" if count == 1 else f"{text}_many"]
    return found.format(count=count or 0, **values)


def headline(
    language: str,
    who: str | None,
    kind: str,
    place: str | None,
    things: int | None = None,
    mentions: int = 0,
) -> str:
    """``Giulia Rossi ti ha menzionato in #lancio``: the title of a push notification.
    ``things`` is how many it sums up, for the kinds that do; ``mentions`` in how many places
    who just joined was mentioned."""
    if kind == "invited_mentions":
        return _counted(language, "mentioned", things)
    if kind == "invited_assignments":
        lead = _counted(language, "assigned", things)
        return _counted(language, "and_mentioned", mentions, lead=lead) if mentions else lead
    text = _TEXT[language]
    where = text["in"].format(place=place) if place else ""
    if kind == "page_verification_expired":
        return text["page_verification"] + where
    if kind == "assigned_row_due":
        return text["task_due_named"].format(place=place) if place else text[kind]
    if kind == "automation_paused":
        return text["automation_paused"] + where
    if kind in ("meeting_prep", "access_given"):
        return text[f"{kind}_named"].format(place=place) if place else text[kind]
    if kind in (
        "database_form_submission",
        "page_date",
        "access_end",
        "access_review",
        "access_review_ended",
    ):
        return text[kind] + where
    if kind == "access_requested" and place:
        return text["access_requested_named"].format(who=who or text["someone"], place=place)
    return f"{who or text['someone']} {_phrase(language, kind)}{where}"


def _time_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


async def send_email(user_id: uuid.UUID, source_type: str, source_id: uuid.UUID) -> None:
    """The task: one e-mail about one place, if it is still needed. Safe to run twice."""
    async with SessionLocal() as session:
        sent = await _send(session, user_id, source_type, source_id)
        await session.commit()
    if sent:
        logger.info("Sent a notification e-mail (%d notification(s))", sent)


async def _lock_source_tenancy(
    session: AsyncSession, source_type: str, source_id: uuid.UUID
) -> bool:
    """Keep pending mail ordered with trash, restore and moves of the source."""
    source = registry.get_source(source_type)
    if source is None:
        return True
    sources = source.tenancy().subquery()
    lookup = (
        select(sources.c.workspace_id, sources.c.project_id)
        .where(sources.c.id == source_id)
        .order_by(sources.c.workspace_id, sources.c.project_id)
    )
    tenancies = (await session.execute(lookup)).all()
    while tenancies:
        active = True
        for tenancy in tenancies:
            if not await permissions.lock_active_tenancy(session, *tenancy):
                active = False
                break
        current = (await session.execute(lookup)).all()
        if current == tenancies:
            return active
        tenancies = current
    return True


async def _send(
    session: AsyncSession, user_id: uuid.UUID, source_type: str, source_id: uuid.UUID
) -> int:
    query = (
        select(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.source_type == source_type,
            Notification.source_id == source_id,
            Notification.emailed_at.is_(None),
            Notification.read_at.is_(None),
            permissions.active_workspace(Notification.workspace_id),
        )
        .order_by(Notification.created_at, Notification.id)
    )
    pending = list(await session.scalars(query))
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
    enabled = (
        user is not None
        and user.is_active
        and chosen.email_enabled
        and mail.configured()
        and mail.deliverable(user.email)
    )
    now = datetime.now(UTC)
    due = pending[0].created_at + timedelta(minutes=chosen.email_delay_minutes)
    ready_at = max(due, preferences.held_until(chosen, now) or due)
    online = (
        enabled
        and ready_at <= now
        and (await realtime.presence_of(session, [user_id], by_hand=False))[user_id] == "online"
    )
    shown = {}
    if enabled and ready_at <= now and not online:
        shown = await service.render_for_email(session, user_id, pending)

    if not await _lock_source_tenancy(session, source_type, source_id):
        return 0
    if user is None or not enabled:
        await close(pending)
        return 0
    if ready_at > now:
        await _enqueue(session, user_id, source_type, source_id, ready_at - datetime.now(UTC))
        return 0
    if online:
        # They are in the app: the notification is there for them.
        await close(pending)
        return 0
    # Withdrawals can delete these rows while holding access locks. Take the
    # delivery locks first, then claim the notifications that are still pending.
    shown = await service.recheck_delivery(session, user_id, pending, shown)
    pending = list(
        await session.scalars(
            query.where(Notification.id.in_([row.id for row in pending])).with_for_update(
                skip_locked=True
            )
        )
    )
    visible = [row for row in pending if row.id in shown]
    if not visible:
        await close(pending)
        return 0
    detail = await preferences.detail(session, chosen, visible[0].workspace_id)
    names = await people.names(
        session,
        Principal(user_id=user.id, two_step_verified=True),
        [row.actor_id for row in visible],
    )
    place = shown[visible[-1].id].place
    language = mail.language_of(user.language)
    text = _TEXT[language]
    workspace = await session.get_one(Workspace, visible[0].workspace_id)
    zone = _time_zone(chosen.time_zone)
    full = detail == "full"
    items = []
    for row in visible:
        label = (
            text["reply"]
            if row.kind in _REPLY_KINDS
            else text["thread"]
            if row.kind in _THREAD_KINDS
            else None
        )
        if thing := _THINGS.get(row.kind):
            who = mail.Person(text[thing[0]], thing[1])
        elif row.kind == "invited_assignments":
            who = mail.Person(_counted(language, "things", shown[row.id].count), "✓")
        elif row.kind == "invited_mentions":
            who = mail.Person(_counted(language, "places", shown[row.id].count), "@")
        elif row.kind == "access_end":
            person = shown[row.id].extra["person"]
            who = mail.Person(
                text["access_of"].format(person=person) if person else text["your_access"], "◷"
            )
        else:
            who = mail.Person(names.get(row.actor_id, text["someone"]))
        items.append(
            mail.Item(
                who,
                _phrase(language, row.kind),
                time=row.created_at.astimezone(zone).strftime("%H:%M"),
                quote=shown[row.id].excerpt if full else None,
                link=(label, weblinks.absolute(shown[row.id].path)) if label else None,
            )
        )
    count = len(visible)
    first = items[0]
    if count == 1:
        title = f"{first.person.name} {first.phrase}"
        subtitle = text["subtitle"].format(place=place) if place else ""
    else:
        title = text["title_many"].format(count=count)
        subtitle = text["subtitle_since"].format(place=place, time=first.time) if place else ""
    minutes = chosen.email_delay_minutes
    unit = text["minute" if minutes == 1 else "minutes"].format(count=minutes)
    token = unsubscribe_token(user_id)
    email = mail.compose(
        user.email,
        _subject(
            language,
            first.person.name,
            visible[0].kind,
            place,
            count,
            shown[visible[0].id].count,
            shown[visible[0].id].mentions,
        ),
        language=language,
        title=title,
        preheader=first.quote or subtitle or title,
        workspace=mail.Place(workspace.name, workspace.icon),
        subtitle=subtitle,
        subtitle_strong=place or "",
        items=items,
        action=(
            text["open_tasks"]
            if visible[-1].kind == "invited_assignments"
            else text["open_mentions"]
            if visible[-1].kind == "invited_mentions"
            else text["open"].format(place=place)
            if place
            else text["open_conversation"],
            weblinks.absolute(
                # The list of the places is there.
                weblinks.notifications(workspace.slug)
                if visible[-1].kind == "invited_mentions"
                else shown[visible[-1].id].path
            ),
        ),
        note="" if full else text["summary_note"],
        footer=text["footer"].format(minutes=unit),
        footer_links=[
            (text["centre"], weblinks.absolute(weblinks.notifications(workspace.slug))),
            (text["preferences"], weblinks.absolute(weblinks.notification_settings())),
            (text["off"], weblinks.absolute(weblinks.email_unsubscribe(token))),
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
