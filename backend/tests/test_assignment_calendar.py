import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

import pytest
from alembic import command
from sqlalchemy import func, select, update

from syna.auth.models import SessionMethod, User, UserSession
from syna.auth.service import create_session
from syna.backup import alembic_config
from syna.databases.models import CalendarFeed, DatabaseRow, ReminderSweep
from syna.databases.tasks import remind_due_rows
from syna.notifications import email
from syna.notifications.models import Notification
from syna.security import hash_token

from .automation_support import waiting_jobs
from .conftest import PASSWORD
from .database_support import add_property, create_database, create_row, update_row
from .migration_support import historical_downgrade
from .test_comments import mention, open_thread
from .test_mail import rita, send_due, smtp  # noqa: F401
from .test_notifications import centre, total
from .test_push import device, service, subscribe  # noqa: F401 - push service fixture
from .test_two_step_domains import require_two_step

MANAGE = "/me/calendar"
NOW = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)


@pytest.fixture
async def assignment_schema(world):
    table = await create_database(world.owner, world.general, level_rank=0)
    person = await add_property(world.owner, table, "Assignee", "person")
    due = await add_property(world.owner, table, "Due", "date")
    status = await add_property(world.owner, table, "Status", "status")
    done = next(o["id"] for o in status["config"]["options"] if o["group"] == "complete")
    return table, person, due, status, done


@pytest.fixture
async def assignments(world, assignment_schema):
    table, person, due, status, done = assignment_schema

    async def row(title, start=None, *, end=None, owner=None, level=0, complete=False):
        values = {person["id"]: [str((owner or world.editor).id)]}
        if start:
            values[due["id"]] = {"start": start, "end": end}
        values[status["id"]] = done if complete else status["config"]["options"][0]["id"]
        return await create_row(world.owner, table, title, values=values, level_rank=level)

    return row, due["id"]


def unfolded_calendar(response):
    physical = response.content.split(b"\r\n")
    assert physical[-1] == b""
    assert all(len(line) <= 75 and b"\r" not in line and b"\n" not in line for line in physical)
    return response.text.replace("\r\n ", "")


async def test_upgrade_round_one_calendar_preserves_feed(world, db, anonymous, assignments):
    row, _ = assignments
    assigned = await row("Existing assignment", "2026-12-01")
    issued = await world.editor.client.post(MANAGE)
    assert issued.status_code == 201
    url = issued.json()["url"]
    sweep_table = select(func.to_regclass("reminder_sweeps"))
    config = alembic_config()
    try:
        await asyncio.to_thread(historical_downgrade, config, "0361caa99e72")
        assert await db.scalar(sweep_table) is None
        assert assigned["id"] in (await anonymous.get(url)).text
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    assert await db.scalar(sweep_table) is not None
    assert assigned["id"] in (await anonymous.get(url)).text
    assert await remind_due_rows(db, NOW) == 1


async def test_calendar_uses_current_access_and_valid_ical(world, anonymous, assignments):
    row, _ = assignments
    title = "À" * 50 + r", A; B\C" + "\nSecond line"
    all_day = await row(title, "2026-12-01", end="2026-12-03")
    timed = await row("Shift", "2026-12-01T10:30:00+01:00", end="2026-12-01T12:30:00+01:00")
    await row("Undated")
    await row("Someone else's", "2026-12-01", owner=world.admin)
    await row("Confidential", "2026-12-01", level=20)
    await row("Finished", "2026-12-01", complete=True)
    created = await world.editor.client.post(MANAGE)
    assert created.status_code == 201
    url = created.json()["url"]
    response = await anonymous.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert response.headers["cache-control"] == "no-store"
    body = unfolded_calendar(response)
    assert body.count("BEGIN:VEVENT") == 2
    assert body.count("X-SYNA-STATUS:") == 2
    assert "DTSTART;VALUE=DATE:20261201\r\nDTEND;VALUE=DATE:20261204" in body
    assert "DURATION:" not in body
    assert "DTSTART:20261201T093000Z\r\nDTEND:20261201T113000Z" in body
    assert "SUMMARY:" + "À" * 50 + r"\, A\; B\\C\nSecond line" in body
    for event in [all_day, timed]:
        assert f"UID:{event['id']}@syna" in body
        assert f"/pages/{event['id']}" in body

    raised = await world.owner.client.put(f"/pages/{all_day['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    refreshed = await anonymous.get(url)
    assert refreshed.text.count("BEGIN:VEVENT") == 1
    assert all_day["id"] not in refreshed.text
    assert "À" not in refreshed.text
    assert timed["id"] in refreshed.text

    raised = await world.owner.client.put(f"/pages/{timed['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    empty = await anonymous.get(url)
    assert empty.status_code == 200
    body = unfolded_calendar(empty)
    assert body.startswith("BEGIN:VCALENDAR\r\n")
    assert "VEVENT" not in body
    assert body.endswith(
        "BEGIN:VTIMEZONE\r\nTZID:UTC\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\n"
        "TZOFFSETFROM:+0000\r\nTZOFFSETTO:+0000\r\nTZNAME:UTC\r\nEND:STANDARD\r\n"
        "END:VTIMEZONE\r\nEND:VCALENDAR\r\n"
    )


async def test_calendar_all_day_ranges_at_max_date(world, anonymous, assignments):
    row, _ = assignments
    await row("Last two days", "9999-12-30", end="9999-12-31")
    await row("Last day", "9999-12-31")
    issued = await world.editor.client.post(MANAGE)
    assert issued.status_code == 201
    response = await anonymous.get(issued.json()["url"])
    assert response.status_code == 200
    body = unfolded_calendar(response)
    assert "DTSTART;VALUE=DATE:99991230\r\nDURATION:P2D\r\n" in body
    assert "DTSTART;VALUE=DATE:99991231\r\n" in body
    assert body.count("DURATION:") == 1
    assert "DTEND" not in body


async def test_calendar_and_reminders_follow_oidc_session_expiry(world, anonymous, db, assignments):
    row, _ = assignments
    assigned = await row("Due today", "2026-12-01")
    issued = await world.editor.client.post(MANAGE)
    assert issued.status_code == 201
    url = issued.json()["url"]
    await require_two_step(world)

    async def check_assignment(visible):
        calendar = await anonymous.get(url)
        assert calendar.status_code == 200
        assert (f"UID:{assigned['id']}@syna" in calendar.text) == visible
        assert await remind_due_rows(db, NOW) == int(visible)
        # Keep the same reminder eligible for the next sweep.
        await db.rollback()

    await check_assignment(False)
    token = await create_session(db, world.editor.id, method=SessionMethod.OIDC)
    await db.commit()
    await check_assignment(True)
    await db.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_token(token))
        .values(expires_at=datetime.now(UTC) - timedelta(days=1))
    )
    await db.commit()
    await check_assignment(False)


@pytest.mark.parametrize(
    "invalid", ["2026-02-31", "2026-11-30T24:00:00Z", "9999-12-31T23:59:59-01:00"]
)
async def test_assignments_use_first_populated_date(world, anonymous, db, invalid):
    table = await create_database(world.owner, world.general, level_rank=0)
    person = await add_property(world.owner, table, "Assignee", "person")
    first = await add_property(world.owner, table, "Due", "date")
    second = await add_property(world.owner, table, "Follow-up", "date")
    assigned = {person["id"]: [str(world.editor.id)]}
    second_only = await create_row(
        world.owner, table, "Follow-up only", values={**assigned, second["id"]: "2026-12-01"}
    )
    both = await create_row(
        world.owner,
        table,
        "Both dates",
        values={**assigned, first["id"]: "2026-12-05", second["id"]: "2026-12-01"},
    )
    undated = await create_row(world.owner, table, "Undated", values=assigned)

    fallback = await create_row(
        world.owner, table, "Bad first date", values={**assigned, second["id"]: "2026-12-01"}
    )
    record = await db.get(DatabaseRow, UUID(fallback["id"]))
    record.values = {**record.values, first["id"]: {"start": invalid}}
    await db.commit()

    issued = await world.editor.client.post(MANAGE)
    assert issued.status_code == 201
    calendar = await anonymous.get(issued.json()["url"])
    assert calendar.status_code == 200
    events = calendar.text.split("BEGIN:VEVENT")[1:]
    assert len(events) == 3
    for row, start in ((second_only, "20261201"), (fallback, "20261201"), (both, "20261205")):
        event = next(event for event in events if f"UID:{row['id']}@syna" in event)
        assert f"DTSTART;VALUE=DATE:{start}\r\n" in event

    assert await remind_due_rows(db, NOW) == 2
    await db.commit()
    notices = (await centre(world.editor))["items"]
    assert {item["source"]["id"] for item in notices} == {second_only["id"], fallback["id"]}

    feed = await world.editor.client.get("/me/tasks/feed")
    assert feed.status_code == 200, feed.text
    assert [(task["id"], task["due"]) for task in feed.json()["tasks"]] == [
        (fallback["id"], "2026-12-01"),
        (second_only["id"], "2026-12-01"),
        (both["id"], "2026-12-05"),
        (undated["id"], None),
    ]


async def test_malformed_assignment_dates(world, anonymous, db, assignments):
    row, due = assignments
    valid = await row("Due today", "2026-12-01")
    stored = {
        "Text start": {"start": "garbage"},
        "Impossible day": {"start": "2026-13-45"},
        "Numeric start": {"start": 12345},
        "Impossible time": {"start": "2026-12-01T10:99:00Z"},
        "End of day": {"start": "2026-11-30T24:00:00Z"},
        "Scalar date": "2026-12-01",
        "Bad all-day end": {"start": "2026-12-03", "end": 0},
        "Bad timed end": {"start": "2026-12-04T10:00:00Z", "end": "garbage"},
    }
    for title, value in stored.items():
        created = await row(title)
        record = await db.get(DatabaseRow, UUID(created["id"]))
        record.values = {**record.values, due: value}
    await db.commit()

    assert await remind_due_rows(db, NOW) == 1
    await db.commit()
    notices = (await centre(world.editor))["items"]
    assert [item["source"]["id"] for item in notices] == [valid["id"]]

    issued = await world.editor.client.post(MANAGE)
    assert issued.status_code == 201
    calendar = await anonymous.get(issued.json()["url"])
    assert calendar.status_code == 200
    events = calendar.text.split("BEGIN:VEVENT")[1:]
    assert len(events) == 3
    assert any(f"UID:{valid['id']}@syna" in event for event in events)
    for title, start in (
        ("Bad all-day end", "DTSTART;VALUE=DATE:20261203"),
        ("Bad timed end", "DTSTART:20261204T100000Z"),
    ):
        event = next(event for event in events if f"SUMMARY:{title}\r\n" in event)
        assert start + "\r\n" in event
        assert "DTEND" not in event

    feed = await world.editor.client.get("/me/tasks/feed")
    assert feed.status_code == 200, feed.text
    assert {task["title"] for task in feed.json()["tasks"]} == {"Due today", *stored}


async def test_only_a_browser_can_manage_its_secret(world, api, anonymous, db):
    mine = world.editor.client
    assert (await anonymous.get(MANAGE)).status_code == 401
    token, _ = await api.token(world.editor, project_ids=[world.general])
    assert (await token.post(MANAGE)).status_code == 403
    inactive = {"active": False, "url": None, "generation": None}
    assert (await mine.get(MANAGE)).json() == inactive
    issued = await mine.post(MANAGE)
    old = issued.json()["url"]
    secret = old.rsplit("/", 1)[1].removesuffix(".ics")
    assert await db.scalar(select(CalendarFeed.secret_hash)) == hash_token(secret)
    created_at = select(CalendarFeed.created_at).where(CalendarFeed.user_id == world.editor.id)
    generation = issued.json()["generation"]
    assert generation == (await db.scalar(created_at)).isoformat()
    assert (await mine.get(MANAGE)).json() == {
        "active": True,
        "url": None,
        "generation": generation,
    }
    assert (await mine.post(MANAGE)).status_code == 409
    assert (await world.viewer.client.delete(MANAGE)).status_code == 200
    assert (await anonymous.get(old)).status_code == 200
    rotated = await mine.post(MANAGE + "/regenerate")
    new = rotated.json()["url"]
    assert rotated.headers["cache-control"] == "no-store"
    assert old != new
    new_generation = rotated.json()["generation"]
    assert new_generation != generation
    assert new_generation == (await db.scalar(created_at)).isoformat()
    assert (await mine.get(MANAGE)).json() == {
        "active": True,
        "url": None,
        "generation": new_generation,
    }
    unknown = await anonymous.get("/public/calendar/unknown.ics")
    assert unknown.status_code == 404
    assert (await anonymous.get(old)).content == unknown.content
    assert (await anonymous.get(new)).status_code == 200
    await db.execute(update(User).where(User.id == world.editor.id).values(is_active=False))
    await db.commit()
    assert (await anonymous.get(new)).content == unknown.content
    await db.execute(update(User).where(User.id == world.editor.id).values(is_active=True))
    await db.commit()
    assert (await mine.delete(MANAGE)).json() == inactive
    assert (await mine.get(MANAGE)).json() == inactive
    assert (await anonymous.get(new)).status_code == 404


async def test_deactivation_revokes_calendar_feed(world, anonymous):
    editor = world.editor
    issued = await editor.client.post(MANAGE)
    assert issued.status_code == 201
    url = issued.json()["url"]
    assert (await anonymous.get(url)).status_code == 200

    account = f"/instance/users/{editor.id}"
    for active in (False, True):
        response = await world.owner.client.patch(account, json={"is_active": active})
        assert response.status_code == 200
        assert response.json()["is_active"] is active
        assert (await anonymous.get(url)).status_code == 404

    login = await editor.client.post(
        "/auth/login", json={"email": editor.email, "password": PASSWORD}
    )
    assert login.status_code == 200
    assert (await editor.client.get(MANAGE)).json() == {
        "active": False,
        "url": None,
        "generation": None,
    }


async def test_due_reminders_follow_local_days_completion_and_access(world, db, assignments):
    row, due = assignments
    # In Rome it is already December 2. A timed deadline uses the same local-day boundary.
    saved = await world.editor.client.patch(
        "/notifications/settings", json={"time_zone": "Europe/Rome"}
    )
    assert saved.status_code == 200
    catch_up = await row("Catch up", "2026-12-01")
    today = await row("Today", "2026-12-02")
    midnight = await row("Just before midnight", "2026-11-30T23:15:00Z")
    await row("Old deadline", "2026-11-30")
    await row("Tomorrow", "2026-12-02T23:00:00Z")
    await row("No due date")
    await row("Already done", "2026-12-02", complete=True)
    await row("Hidden", "2026-12-02", level=20)
    assert await remind_due_rows(db, NOW) == 3
    await db.commit()
    assert await remind_due_rows(db, NOW) == 0
    await db.commit()
    notices = (await centre(world.editor))["items"]
    assert {item["source"]["id"] for item in notices} == {
        r["id"] for r in (catch_up, today, midnight)
    }
    assert all(item["kind"] == "assigned_row_due" for item in notices)
    assert all(item["path"].endswith("/pages/" + item["source"]["id"]) for item in notices)
    await update_row(world.owner, today, {due: "2026-12-02T12:00:00Z"})
    assert await remind_due_rows(db, NOW) == 1
    await db.commit()
    raised = await world.owner.client.put(f"/pages/{today['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200
    assert all(item["place"] != "Today" for item in (await centre(world.editor))["items"])
    ids = set(await db.scalars(select(Notification.target_id)))
    assert len(ids) == 4


async def test_due_reminders_resume_after_missed_days(world, db, assignments):
    row, _ = assignments
    watermark = select(ReminderSweep.swept_through).where(ReminderSweep.name == "assigned_row_due")
    assert await remind_due_rows(db, NOW) == 0
    await db.commit()
    assert await db.scalar(watermark) == NOW

    missed = await row("Due during downtime", "2026-12-02")
    resumed = datetime(2026, 12, 5, 10, tzinfo=UTC)
    assert await remind_due_rows(db, resumed) == 1
    await db.commit()
    (notice,) = (await centre(world.editor))["items"]
    assert notice["source"]["id"] == missed["id"]
    assert await remind_due_rows(db, resumed) == 0
    assert await remind_due_rows(db, NOW) == 0
    assert await db.scalar(watermark) == resumed


@pytest.mark.usefixtures("service")
async def test_reminder_mail_obeys_settings_and_rechecks_access(
    world,
    db,
    assignments,
    rita,  # noqa: F811 - shared mail fixture
    smtp,  # noqa: F811 - shared mail fixtures
):
    row, _ = assignments
    await subscribe(rita, device()[0])
    first = await row("Send this", "2026-12-01", owner=rita)
    hidden = await row("Withhold this", "2026-12-01", owner=rita)
    assert await remind_due_rows(db, NOW) == 2
    await db.commit()
    raised = await world.owner.client.put(f"/pages/{hidden['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200
    assert await waiting_jobs("notifications.send_push") == []
    assert await send_due(db, rita, hidden["id"], source_type="page") == 0
    assert await send_due(db, rita, first["id"], source_type="page") == 1
    assert "Send this" in smtp.messages[-1]["Subject"]
    await rita.client.patch("/notifications/settings", json={"email_enabled": False})
    disabled = await row("Only in app", "2026-12-01", owner=rita)
    assert await remind_due_rows(db, NOW) == 1
    await db.commit()
    assert await send_due(db, rita, disabled["id"], source_type="page") == 0
    assert len(smtp.messages) == 1
    assert "Only in app" in [item["place"] for item in (await centre(rita))["items"]]


async def test_reminder_mail_rechecks_current_assignment(
    world,
    db,
    assignments,
    assignment_schema,
    rita,  # noqa: F811
    smtp,  # noqa: F811
):
    row, due = assignments
    _, person, _, status, done = assignment_schema
    reassigned = await row("Reassigned", "2026-12-01", owner=rita)
    completed = await row("Completed", "2026-12-01", owner=rita)
    postponed = await row("Postponed", "2026-12-01", owner=rita)
    assert await remind_due_rows(db, NOW) == 3
    await db.commit()

    await update_row(world.owner, reassigned, {person["id"]: [str(world.editor.id)]})
    await update_row(world.owner, completed, {status["id"]: done})
    await update_row(world.owner, postponed, {due: "2026-12-03"})
    assert (await centre(rita))["items"] == []
    for stale in (reassigned, completed):
        assert await send_due(db, rita, stale["id"], source_type="page") == 0
    assert smtp.messages == []

    assert await remind_due_rows(db, NOW + timedelta(days=2)) == 2
    await db.commit()
    (editor_notice,) = (await centre(world.editor))["items"]
    assert editor_notice["source"]["id"] == reassigned["id"]
    (notice,) = (await centre(rita))["items"]
    assert notice["source"]["id"] == postponed["id"]
    assert notice["target"]["id"] == str(uuid5(UUID(postponed["id"]), "2026-12-03"))
    assert await send_due(db, rita, postponed["id"], source_type="page") == 1
    (message,) = smtp.messages
    assert message["Subject"] == "“Postponed” is due"
    assert smtp.text().count("* Your task is due") == 1


async def test_stale_reminders_do_not_count_or_take_a_page_slot(
    world, db, assignments, assignment_schema
):
    row, _ = assignments
    _, person, _, _, _ = assignment_schema
    rows = []
    for title in ("Oldest", "Visible", "Reassigned"):
        rows.append(await row(title, "2026-12-01"))
        assert await remind_due_rows(db, NOW) == 1
        await db.commit()
    oldest, visible, stale = rows
    await update_row(world.owner, stale, {person["id"]: [str(world.admin.id)]})

    first = await centre(world.editor, limit=1, unread=True)
    assert first["unread_count"] == await total(world.editor) == 2
    assert [item["source"]["id"] for item in first["items"]] == [visible["id"]]
    assert first["has_more"]
    second = await centre(world.editor, limit=1, unread=True, before=first["items"][0]["id"])
    assert [item["source"]["id"] for item in second["items"]] == [oldest["id"]]
    assert not second["has_more"]


async def test_reminder_mail_rechecks_oidc_session_at_handoff(
    world,
    db,
    assignments,
    monkeypatch,
    rita,  # noqa: F811
    smtp,  # noqa: F811
):
    row, _ = assignments
    send = await row("Active OIDC session", "2026-12-01", owner=rita)
    withhold = await row("Expired OIDC session", "2026-12-01", owner=rita)
    # A comment on the same row shares the mail batch and follows ordinary mail access.
    await open_thread(world.owner, send["id"], [mention(rita)])
    assert await total(rita) == 1
    await require_two_step(world)
    token = await create_session(db, rita.id, method=SessionMethod.OIDC)
    assert await remind_due_rows(db, NOW) == 2
    await db.commit()
    assert await send_due(db, rita, send["id"], source_type="page") == 1

    lock_source = email._lock_source_tenancy

    async def expire_before_handoff(session, source_type, source_id):
        await session.execute(
            update(UserSession)
            .where(UserSession.token_hash == hash_token(token))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        return await lock_source(session, source_type, source_id)

    monkeypatch.setattr(email, "_lock_source_tenancy", expire_before_handoff)
    assert await send_due(db, rita, withhold["id"], source_type="page") == 0
    assert [message["Subject"] for message in smtp.messages] == ["“Active OIDC session” is due"]
