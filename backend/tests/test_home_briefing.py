"""The summary of the Home briefing: once a day, within each ceiling, only what stays readable."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import llm
from syna.home import briefing
from syna.llm.models import LlmUsage
from syna.notifications import preferences
from syna.pages.models import Page
from syna.workspaces.models import Project

from .ask_support import FakeChat, install_models
from .conftest import Actor, Api, World, wait_for_waiters
from .database_support import add_property, create_database, create_row
from .test_favourites import page
from .test_llm import set_ceiling
from .test_memory_api import extracted, imported, queue_reviews


async def summary(actor: Actor, method: str = "GET", **params) -> dict:
    response = await actor.client.request(method, "/me/home/briefing/summary", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def echo(fake: FakeChat) -> None:
    """Answer with one sentence naming every item sent, which shows any leak."""

    def text(body: dict) -> str:
        items = json.loads(body["messages"][-1]["content"])["items"]
        titles = ", ".join(item["title"] for item in items)
        cites = [item["number"] for item in items]
        return json.dumps({"sentences": [{"text": f"Look at {titles} [1].", "cites": cites}]})

    fake._text = text  # type: ignore[method-assign]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    fake = install_models(monkeypatch)
    echo(fake)
    return fake


async def test_summary_is_written_once_a_day_within_the_ceiling(
    world: World, model: FakeChat, db: AsyncSession
) -> None:
    launch = await page(world.admin, world.general, "Launch plan", level_rank=0)
    await page(world.admin, world.general, "Board minutes", level_rank=20)
    await set_ceiling(world, 10)

    assert await summary(world.owner) == {"state": "available", "sentences": []}
    assert model.requests == []

    written = await summary(world.owner, "POST", language="it")
    assert written["state"] == "ready"
    [sentence] = written["sentences"]
    assert sentence == {
        "text": "Look at Launch plan.",
        "cites": [{"kind": "page", "id": launch["id"]}],
    }
    assert len(model.requests) == 1
    assert not model.sent("Board minutes")
    assert "Italian" in json.dumps(model.requests[0])

    # Once a day per language: later calls read what was written.
    assert await summary(world.owner, "POST", language="it") == written
    assert await summary(world.owner, language="it") == written
    assert len(model.requests) == 1
    assert (await summary(world.owner))["state"] == "available"
    usage = await db.scalar(
        select(func.count()).select_from(LlmUsage).where(LlmUsage.feature == "home.briefing")
    )
    assert usage == 1

    # A sentence goes once what it cites can no longer be read.
    await db.execute(
        update(Page).where(Page.id == uuid.UUID(launch["id"])).values(trashed_at=func.now())
    )
    await db.commit()
    assert await summary(world.owner, language="it") == {"state": "ready", "sentences": []}


async def test_the_model_gets_only_numbers_kinds_and_own_titles(
    world: World, model: FakeChat, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Readable", level_rank=0)
    await extracted(db, "Untitled fact body", source)
    await extracted(db, "Titled fact body", source, title="Budget check")
    await page(world.admin, world.general, "Launch plan", level_rank=0)

    written = await summary(world.owner, "POST")

    # Both inputs are still readable: the sentence stays.
    assert len(written["sentences"]) == 1
    [request] = model.requests
    assert json.loads(request["messages"][-1]["content"]) == {
        "items": [
            {"number": 1, "type": "changed by someone else", "title": "Launch plan"},
            {"number": 2, "type": "fact to review", "title": "Budget check"},
        ]
    }
    assert not model.sent("fact body")


def answer(fake: FakeChat, *sentences: tuple[object, list]) -> None:
    reply = {"sentences": [{"text": text, "cites": cites} for text, cites in sentences]}
    fake._text = lambda body: json.dumps(reply)  # type: ignore[method-assign]


async def test_a_sentence_goes_with_anything_its_call_saw(
    world: World, model: FakeChat, db: AsyncSession
) -> None:
    memo = await page(world.admin, world.general, "Layoff memo", level_rank=0)
    launch = await page(world.admin, world.general, "Launch plan", level_rank=0)
    # The text names both pages but cites one; a citation of nothing it was given voids it.
    answer(
        model,
        ("The layoff memo and the launch plan changed.", [1]),
        ("Something else entirely.", [1, 99]),
    )
    written = await summary(world.owner, "POST")
    assert written["sentences"] == [
        {
            "text": "The layoff memo and the launch plan changed.",
            "cites": [{"kind": "page", "id": launch["id"]}],
        }
    ]
    await db.execute(
        update(Page).where(Page.id == uuid.UUID(memo["id"])).values(trashed_at=func.now())
    )
    await db.commit()
    assert await summary(world.owner) == {"state": "ready", "sentences": []}


async def test_no_model_is_called_once_the_sentences_are_enough(
    world: World, model: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    await page(world.outsider, world.other_general, "Other plan", level_rank=0)
    monkeypatch.setattr(briefing, "MAX_SENTENCES", 1)
    written = await summary(world.owner, "POST")
    assert len(written["sentences"]) == 1
    assert len(model.requests) == 1


async def test_overlapping_writes_call_once_and_show_only_what_is_still_readable(
    world: World, model: FakeChat, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    launch = await page(world.admin, world.general, "Launch plan", level_rank=0)
    started, release = asyncio.Event(), asyncio.Event()
    complete = llm.complete

    async def slow(*args, **kwargs):
        started.set()
        await release.wait()
        return await complete(*args, **kwargs)

    monkeypatch.setattr(llm, "complete", slow)
    first = asyncio.create_task(summary(world.owner, "POST"))
    await started.wait()
    second = asyncio.create_task(summary(world.owner, "POST"))
    await wait_for_waiters(1)
    # The page goes while the model writes and the second request waits.
    await db.execute(
        update(Page).where(Page.id == uuid.UUID(launch["id"])).values(trashed_at=func.now())
    )
    await db.commit()
    release.set()
    assert await first == await second == {"state": "ready", "sentences": []}
    assert len(model.requests) == 1


async def test_each_workspace_call_sends_only_what_is_still_readable(
    world: World, model: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    await page(world.outsider, world.other_general, "Other plan", level_rank=0)
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    started, release = asyncio.Event(), asyncio.Event()
    complete = llm.complete

    async def slow(*args, **kwargs):
        if not started.is_set():
            started.set()
            await release.wait()
        return await complete(*args, **kwargs)

    monkeypatch.setattr(llm, "complete", slow)
    written = asyncio.create_task(summary(world.editor, "POST"))
    await started.wait()
    # The editor leaves the other workspace while the first workspace's model writes.
    removed = await world.owner.client.delete(
        f"/workspaces/{world.other}/members/{world.editor.id}"
    )
    assert removed.status_code == 204, removed.text
    release.set()
    assert len((await written)["sentences"]) == 1
    assert len(model.requests) == 1
    assert not model.sent("Other plan")


async def test_snoozed_items_reach_no_model_and_no_sentence(world: World, model: FakeChat) -> None:
    launch = await page(world.admin, world.general, "Launch plan", level_rank=0)
    memo = await page(world.admin, world.general, "Snoozed memo", level_rank=0)
    written = await summary(world.owner, "POST", snoozed=[memo["id"]])
    assert not model.sent("Snoozed memo")
    assert written["sentences"][0]["cites"] == [{"kind": "page", "id": launch["id"]}]
    # Snoozed after the summary was written: the sentence citing it is no longer shown.
    assert await summary(world.owner, snoozed=[launch["id"]]) == {
        "state": "ready",
        "sentences": [],
    }


async def test_a_sentence_goes_once_anything_its_call_saw_is_kept_out(
    world: World, model: FakeChat
) -> None:
    memo = await page(world.admin, world.secret, "Layoff memo", level_rank=0)
    await page(world.outsider, world.other_general, "Other plan", level_rank=0)
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    # Each call's sentence cites its first item: in Acme the launch plan, which the
    # sentence names together with the memo.
    answer(model, ("The layoff memo and the launch plan changed.", [1]))
    written = await summary(world.owner, "POST")
    assert len(written["sentences"]) == 2
    other = written["sentences"][1]
    # Snoozing the memo, which no sentence cites, drops the one whose call saw it.
    assert await summary(world.owner, snoozed=[memo["id"]]) == {
        "state": "ready",
        "sentences": [other],
    }
    # So does leaving the memo's project out of the briefing.
    await settle(world.owner, briefing_hidden_projects=[world.secret])
    assert await summary(world.owner) == {"state": "ready", "sentences": [other]}


async def test_due_rows_are_cited_as_tasks(world: World, model: FakeChat) -> None:
    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    due = await add_property(world.owner, table, "Due", "date")
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    row = await create_row(
        world.owner,
        table,
        "Send the quote",
        values={person["id"]: [str(world.editor.id)], due["id"]: yesterday},
    )
    await create_row(
        world.owner,
        table,
        "Next month",
        values={person["id"]: [str(world.editor.id)], due["id"]: "2099-01-01"},
    )
    written = await summary(world.editor, "POST")
    prompt = json.loads(model.requests[0]["messages"][-1]["content"])
    tasks = [item for item in prompt["items"] if item["type"] == "overdue"]
    assert [item["title"] for item in tasks] == ["Send the quote"]
    assert {"kind": "task", "id": row["id"]} in written["sentences"][0]["cites"]


async def test_nothing_is_sent_above_the_ceiling_or_without_a_model(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await page(world.admin, world.general, "Board minutes", level_rank=20)
    await set_ceiling(world, 10)
    fake = install_models(monkeypatch)
    echo(fake)
    assert await summary(world.owner, "POST") == {"state": "limited", "sentences": []}
    await set_ceiling(world, None)
    offline = install_models(monkeypatch, chat=False)
    assert await summary(world.owner) == {"state": "no_model", "sentences": []}
    assert await summary(world.owner, "POST") == {"state": "no_model", "sentences": []}
    assert fake.requests == offline.requests == []


async def test_a_failed_answer_is_not_kept(world: World, model: FakeChat) -> None:
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    model.status = 500
    assert await summary(world.owner, "POST") == {"state": "failed", "sentences": []}
    model.status = 200
    answer(model, ("Nothing it was given.", [7]))
    assert await summary(world.owner, "POST") == {"state": "failed", "sentences": []}
    assert await summary(world.owner) == {"state": "available", "sentences": []}
    # Valid citations with something other than text in place of the sentence.
    answer(model, ({"note": "not a sentence"}, [1]), (["a", "list"], [1]))
    assert await summary(world.owner, "POST") == {"state": "failed", "sentences": []}
    assert await summary(world.owner) == {"state": "available", "sentences": []}
    echo(model)
    assert (await summary(world.owner, "POST"))["state"] == "ready"


async def settle(actor: Actor, **change) -> None:
    response = await actor.client.patch("/notifications/settings", json=change)
    assert response.status_code == 200, response.text


async def test_a_briefing_turned_off_calls_no_model(world: World, model: FakeChat) -> None:
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    await settle(world.owner, briefing_enabled=False)
    assert await summary(world.owner) == {"state": "off", "sentences": []}
    assert await summary(world.owner, "POST") == {"state": "off", "sentences": []}
    assert model.requests == []
    await settle(world.owner, briefing_enabled=True)
    assert (await summary(world.owner, "POST"))["state"] == "ready"


async def test_hidden_projects_stay_out(world: World, model: FakeChat) -> None:
    await page(world.admin, world.general, "Launch plan", level_rank=0)
    await settle(world.owner, briefing_hidden_projects=[world.general])
    settings = (await world.owner.client.get("/notifications/settings")).json()
    assert settings["briefing_hidden_projects"] == [world.general]
    assert await summary(world.owner, "POST") == {"state": "empty", "sentences": []}
    assert model.requests == []


async def test_what_is_due_is_read_on_the_readers_calendar(world: World, model: FakeChat) -> None:
    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    due = await add_property(world.owner, table, "Due", "date")
    zone = ZoneInfo("Pacific/Pago_Pago")  # UTC-11 all year
    today = datetime.now(zone).date()
    # Late tonight there is already tomorrow in UTC.
    late = datetime.combine(today, time(23, 30), tzinfo=zone).astimezone(UTC)
    await create_row(
        world.owner,
        table,
        "Call the bank",
        values={person["id"]: [str(world.editor.id)], due["id"]: late.isoformat()},
    )
    await settle(world.editor, time_zone="Pacific/Pago_Pago")
    # The zone is the one the person saved: a request cannot pick another day.
    written = await summary(world.editor, "POST", time_zone="Pacific/Kiritimati")
    prompt = json.loads(model.requests[0]["messages"][-1]["content"])
    assert {"number": 1, "type": "due today", "title": "Call the bank"} in prompt["items"]
    assert await summary(world.editor, "POST", time_zone="UTC") == written
    assert len(model.requests) == 1


async def test_a_day_is_where_the_person_is_until_they_choose(
    world: World, model: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []
    today_in = briefing.today_in
    monkeypatch.setattr(briefing, "today_in", lambda zone: asked.append(zone) or today_in(zone))
    await summary(world.editor)
    told = await world.editor.client.patch("/auth/me", json={"time_zone": "Europe/Rome"})
    assert told.status_code == 200, told.text
    # Never one a request picks.
    await summary(world.editor, time_zone="Pacific/Kiritimati")
    await settle(world.editor, time_zone="Pacific/Pago_Pago")
    await summary(world.editor)
    # UTC too, once it is a choice.
    await settle(world.editor, time_zone="UTC")
    await settle(world.editor, briefing_enabled=True)
    await summary(world.editor)
    assert asked == ["UTC", "Europe/Rome", "Pacific/Pago_Pago", "UTC"]


async def test_a_token_sees_and_replaces_no_hidden_project_beyond_its_reach(
    world: World, api: Api
) -> None:
    hidden = [world.general, world.secret, world.other_general]
    await settle(world.owner, briefing_hidden_projects=hidden)
    scoped, _ = await api.token(world.owner, project_ids=[world.general])
    settings = (await scoped.get("/notifications/settings")).json()
    assert settings["briefing_hidden_projects"] == [world.general]
    response = await scoped.patch("/notifications/settings", json={"briefing_hidden_projects": []})
    assert response.status_code == 403
    assert response.json()["code"] == "auth.session_required"
    # What a token may change still answers with its own reach only.
    response = await scoped.patch("/notifications/settings", json={"briefing_enabled": False})
    assert response.json()["briefing_hidden_projects"] == [world.general]
    settings = (await world.owner.client.get("/notifications/settings")).json()
    assert settings["briefing_hidden_projects"] == hidden


async def test_settings_list_only_hidden_projects_the_caller_reaches_now(
    world: World, api: Api, db: AsyncSession
) -> None:
    gone = (await api.create_project(world.owner, world.acme, "Gone"))["id"]
    hidden = [world.general, world.other_general, gone]
    await settle(world.editor, briefing_hidden_projects=hidden)
    scoped, _ = await api.token(world.editor, project_ids=[world.general, gone])
    await db.execute(
        update(Project).where(Project.id == uuid.UUID(gone)).values(trashed_at=func.now())
    )
    await db.commit()
    removed = await world.owner.client.delete(
        f"/workspaces/{world.other}/members/{world.editor.id}"
    )
    assert removed.status_code == 204, removed.text
    # A trashed project and a workspace left behind are listed to no caller.
    for client in (world.editor.client, scoped):
        settings = (await client.get("/notifications/settings")).json()
        assert settings["briefing_hidden_projects"] == [world.general]
    response = await world.editor.client.patch(
        "/notifications/settings", json={"briefing_enabled": False}
    )
    assert response.json()["briefing_hidden_projects"] == [world.general]


async def test_a_token_change_keeps_what_a_session_changed_meanwhile(
    world: World, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    scoped, _ = await api.token(world.owner, project_ids=[world.general])
    read = preferences.get_preferences
    calls = 0

    async def racing(session: AsyncSession, user_id: uuid.UUID):
        nonlocal calls
        found = await read(session, user_id)
        calls += 1
        if calls == 2:
            # Between the token's read and its write, the browser hides a project.
            await settle(world.owner, briefing_hidden_projects=[world.general])
        return found

    monkeypatch.setattr(preferences, "get_preferences", racing)
    response = await scoped.patch("/notifications/settings", json={"briefing_enabled": False})
    assert response.status_code == 200, response.text
    assert response.json()["briefing_enabled"] is False
    assert response.json()["briefing_hidden_projects"] == [world.general]
    monkeypatch.undo()
    settings = (await world.owner.client.get("/notifications/settings")).json()
    assert settings["briefing_hidden_projects"] == [world.general]
    assert settings["briefing_enabled"] is False
