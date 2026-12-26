"""The date of each source: given to the model and shown with the answer."""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask.service import SYSTEM_PROMPT
from syna.memory import dating
from syna.memory import service as memory
from syna.memory.dating import Dates
from syna.memory.models import FactOrigin, MemoryItem

from .ask_support import FakeChat, ask, install_models
from .conftest import World
from .search_support import imported, note, run_jobs

JANUARY = datetime(2026, 1, 10, 9, tzinfo=UTC)
MARCH = datetime(2026, 3, 5, 9, tzinfo=UTC)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.mark.parametrize(
    ("dates", "text"),
    [
        (Dates(MARCH, JANUARY, MARCH), "Date: written 2026-01-10, last changed 2026-03-05"),
        (Dates(MARCH, JANUARY, JANUARY), "Date: written 2026-01-10"),
        (Dates(MARCH, None, JANUARY), "Date: last changed 2026-01-10"),
        (Dates(MARCH, JANUARY, of_source=True), "Date: taken from a source of 2026-01-10"),
        (Dates(MARCH), "Date: unknown (added to Syna on 2026-03-05)"),
    ],
)
def test_a_date_in_words(dates: Dates, text: str) -> None:
    assert dates.text() == text


async def test_the_model_and_the_reader_get_the_date_at_the_source(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await imported(
        db,
        world.general,
        "Travel policy",
        "The travel allowance is 40 euros a day.",
        created_at=JANUARY,
        updated_at=MARCH,
    )
    await imported(db, world.general, "Old travel sheet", "The travel allowance is 30 euros a day.")
    await run_jobs()

    turn = await ask(
        world.viewer.client, "How much is the travel allowance?", workspace_id=world.acme
    )

    [prompt] = fake.prompts()
    today = datetime.now(UTC).date().isoformat()
    assert "Date: written 2026-01-10, last changed 2026-03-05" in prompt
    assert f"Date: unknown (added to Syna on {today})" in prompt
    assert "say that they disagree" in SYSTEM_PROMPT
    dated = {source["title"]: source["dated_at"] for source in turn["sources"]}
    assert dated["Travel policy"].startswith("2026-03-05")
    assert dated["Old travel sheet"] is None

    # The same when the conversation is opened again.
    saved = await world.viewer.client.get(f"/ask/conversations/{turn['conversation_id']}")
    assert saved.status_code == 200, saved.text
    again = {s["title"]: s["dated_at"] for s in saved.json()["turns"][0]["sources"]}
    assert again == dated


async def test_a_fact_has_the_date_of_its_source(db: AsyncSession, world: World) -> None:
    source = await imported(db, world.general, "Minutes", "We moved.", updated_at=JANUARY)
    undated = await imported(db, world.general, "Undated", "We moved again.")
    facts = [
        await memory.create_fact(
            db,
            world.owner.principal,
            project_id=uuid.UUID(world.general),
            title=None,
            body=f"The office moved, says {name}.",
            origin=origin,
            evidence_ids=[item.id],
        )
        for name, item, origin in (
            ("one", source, FactOrigin.AUTO),
            ("two", undated, FactOrigin.AUTO),
            ("three", source, FactOrigin.MANUAL),
        )
    ]
    await db.commit()
    found = await dating.dates(db, [fact.id for fact in facts])
    taken, unknown, written = (found[fact.id] for fact in facts)
    assert taken.text() == "Date: taken from a source of 2026-01-10"
    assert unknown.latest is None
    assert written.latest.date() == datetime.now(UTC).date()


async def test_a_note_is_dated_by_its_text(db: AsyncSession, world: World) -> None:
    item = await note(db, world.owner, world.general, "Plan", "We ship in May.")
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == item.id)
        .values(occurred_at=JANUARY, content_changed_at=MARCH)
    )
    found = (await dating.dates(db, [item.id]))[item.id]
    assert (found.written.date(), found.latest.date()) == (date(2026, 1, 10), date(2026, 3, 5))
