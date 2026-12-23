"""Dates written in the text of a page: Markdown, reminders, public pages."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp import content
from syna.notifications.models import Notification
from syna.pages import dates, document
from syna.pages.models import Page, PageDateReminder

from .conftest import World
from .test_page_memory import create as create_page
from .test_page_memory import settle

USER = "0b0f3c52-8a57-4d0c-9a56-5f2f4b1a3c11"


@pytest.mark.parametrize(
    "line",
    [
        "Due [2026-12-24](syna://date/2026-12-24)",
        "Due [2026-12-24 09:00](syna://date/2026-12-24T09:00+01:00)",
        f"Due [2026-12-24 09:00](syna://date/2026-12-24T09:00+01:00?remind={USER}), then rest",
    ],
)
def test_a_date_is_read_and_written_back(line: str) -> None:
    page = content.from_markdown(line)
    assert any(node["type"] == document.DATE_MENTION for node in document.nodes(page))
    assert content.to_markdown(page, {}, {}).strip() == line


@pytest.mark.parametrize(
    "address",
    ["syna://date/2026-13-40", "syna://date/tomorrow", "syna://date/2026-12-24T09:00"],
)
def test_what_is_not_a_date_stays_text(address: str) -> None:
    page = content.from_markdown(f"Due [soon]({address})")
    assert not any(node["type"] == document.DATE_MENTION for node in document.nodes(page))


def test_a_day_alone_reminds_nobody() -> None:
    assert dates.attrs_of(f"syna://date/2026-12-24?remind={USER}") == {
        "date": "2026-12-24",
        "remind": "",
    }


async def _pending(db: AsyncSession, page_id: str) -> list[tuple[str, datetime]]:
    db.expire_all()
    rows = await db.scalars(
        select(PageDateReminder)
        .where(PageDateReminder.page_id == page_id)
        .order_by(PageDateReminder.due_at)
    )
    return [(str(row.user_id), row.due_at) for row in rows]


async def test_a_reminder_follows_its_date_and_comes_once(db: AsyncSession, world: World) -> None:
    page = await create_page(world.editor, world.general, "Launch")
    me = str(world.editor.id)
    first = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    await settle(page["id"], ["Due ", ("date", first.isoformat(), me)])
    assert await _pending(db, page["id"]) == [(me, first)]
    text = await db.scalar(select(Page.content_text).where(Page.id == page["id"]))
    assert text == f"Due {first:%Y-%m-%d %H:%M}"
    # Moved, then a day alone, a past date and nobody: only the moved one is left.
    moved = first + timedelta(hours=2)
    past = first - timedelta(days=9)
    await settle(
        page["id"],
        [
            ("date", moved.isoformat(), me),
            ("date", "2030-01-01", me),
            ("date", past.isoformat(), me),
            ("date", first.isoformat(), ""),
        ],
    )
    assert await _pending(db, page["id"]) == [(me, moved)]
    assert await dates.notify_due(db) == 0
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
    for _ in range(2):
        # Written again just after it came, it does not come twice.
        await settle(page["id"], [("date", due.isoformat(), me)])
        assert await dates.notify_due(db) == 1
        await db.commit()
        assert await _pending(db, page["id"]) == []
    notices = list(await db.scalars(select(Notification).where(Notification.kind == "page_date")))
    assert [(str(n.user_id), str(n.source_id)) for n in notices] == [(me, page["id"])]
    shown = (await world.editor.client.get("/notifications")).json()
    entry = next(n for n in shown["items"] if n["kind"] == "page_date")
    assert entry["place"] == "Launch"
    assert page["id"] in entry["path"]


async def test_who_cannot_read_the_page_is_not_reminded(db: AsyncSession, world: World) -> None:
    page = await create_page(world.editor, world.general)
    soon = datetime.now(UTC) + timedelta(days=1)
    await settle(page["id"], [("date", soon.isoformat(), str(world.outsider.id))])
    await db.execute(update(PageDateReminder).values(due_at=datetime.now(UTC)))
    await db.commit()
    assert await dates.notify_due(db) == 1
    assert not list(await db.scalars(select(Notification).where(Notification.kind == "page_date")))
