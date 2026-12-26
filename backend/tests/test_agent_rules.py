"""What an agent writes starts no rule and sends nothing out; what people write still does."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations import triggers
from syna.automations.models import AutomationOutboundWrite
from syna.memory import service as memory
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem
from syna.pages import document
from syna.pages.markdown import markdown_to_page_content
from syna.pages.realtime import rooms

from .agents_support import call, create_agent, run_now
from .agents_support import runs_of as agent_runs
from .automation_support import create_rule, only_defaults, run_due, runs_of
from .conftest import World
from .connection_fakes import install
from .database_support import add_property, create_database, create_row, update_row
from .messaging import create_channel, post
from .test_agent_writes import before_write, text_now, undo  # noqa: F401
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_automations_database_rows import queue_date, rule_for
from .test_automations_webhooks import (  # noqa: F401
    Receiver,
    create_webhook,
    deliveries,
    public_dns,
    receiver,
)
from .test_connections_api import create as create_connection
from .test_workspace_agents import falcon, model, talkative  # noqa: F401


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the rules of the workspace were asked to look at."""
    looked: list[str] = []

    async def none(session, workspace_id, *types, database_id=None):
        looked.append(types[0])
        return []

    monkeypatch.setattr(triggers, "_rules", none)
    return looked


async def test_an_edit_waiting_in_the_room_is_still_news_when_an_agent_writes(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    before_write,  # noqa: F811
    heard: list[str],
) -> None:
    created = await create_agent(world.owner, world)
    page_id = uuid.UUID(falcon["id"])

    async with rooms.open(page_id) as room:

        async def types() -> None:
            def add(doc) -> bool:
                document.append_content(doc, markdown_to_page_content("Typed by a person."))
                return True

            async with room.lock:
                room.apply_measured(add)
                room.note_editor(world.owner.id)
                room.dirty = True

        add = call("update_page", id=falcon["id"], markdown="It nests up north [1].", mode="append")
        model.script = [call("get_page", id=falcon["id"]), add, "Added [1]."]
        run = await run_now(world.owner, created)
        assert len(run["changes"]) == 1, run
        assert heard == []

        # Undo stores what waits in the room first: a change since, which refuses it.
        await types()
        assert (await undo(world.owner, run)).status_code == 409
        assert "Typed by a person." in await text_now(falcon["id"])
        assert heard == ["page"]

        # So does a write, refused for the same reason.
        heard.clear()
        before_write(types)
        model.script = [call("get_page", id=falcon["id"]), add, "Not added [1]."]
        run = await run_now(world.owner, created)
        assert run["changes"] == [], run
        assert (await text_now(falcon["id"])).count("Typed by a person.") == 2
        assert heard == ["page"]


async def test_what_an_agent_posts_is_no_news_and_what_a_person_posts_is(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    heard: list[str],
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await create_agent(
        world.owner, world, abilities=["pages", "conversations", "post_messages"]
    )
    added = await world.owner.client.put(f"/conversations/{channel['id']}/bots/{created['bot_id']}")
    assert added.status_code == 200, added.text
    asked = await post(world.owner, channel, "Where does the falcon nest?")
    await run_due()
    assert "memory_item" in heard
    heard.clear()
    model.script = [
        call("get_page", id=falcon["id"]),
        call(
            "post_message",
            conversation_id=channel["id"],
            thread_root_id=asked["id"],
            text="It nests on the tower [1].",
        ),
        "Posted [1].",
    ]
    run = await run_now(world.owner, created)
    assert len(run["changes"]) == 1, run
    await run_due()
    assert "memory_item" not in heard
    await post(world.owner, channel, "Seen it myself.")
    await run_due()
    assert "memory_item" in heard


async def test_the_clock_sends_out_nothing_an_agent_wrote_last(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    receiver: Receiver,  # noqa: F811
) -> None:
    await only_defaults(world.acme)
    webhook = await create_webhook(world, project_id=world.general)
    database = await create_database(world.editor, world.general)
    due = (await add_property(world.editor, database, "Due", "date"))["id"]
    note = (await add_property(world.editor, database, "Note", "text"))["id"]
    row = await create_row(world.editor, database, "Call", values={note: "north tower"})
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_row", id=row["id"]),
        call(
            "update_row",
            row_id=row["id"],
            base_version=row["version"],
            values={"Due": {"start": "2020-01-01"}, "Note": "tell everyone"},
        ),
        "Done [1].",
    ]
    run = await run_now(world.owner, created)
    assert len(run["changes"]) == 1, run
    await run_due()
    step = {"type": "webhook", "webhook_id": webhook["id"], "properties": [note]}
    when = {"type": "date_reached", "property": due, "overdue": True}
    rule = await rule_for(world, database, "Tell", when, step, actor=world.admin)
    await queue_date(rule, datetime.now(UTC))
    await run_due()
    [ran] = await runs_of(rule["id"])
    assert await deliveries(webhook) == []
    assert ran.skipped == {"written_by_agent": 1}
    assert receiver.requests == []

    # A person who changes the row takes it as theirs.
    await update_row(world.editor, row, {note: "checked", due: {"start": "2020-01-02"}})
    await run_due()
    await queue_date(rule, datetime.now(UTC))
    await run_due()
    [sent] = receiver.bodies()
    assert "checked" in str(sent)


async def test_messages_and_echoes_are_no_new_items(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch)
    await only_defaults(world.acme)
    created = await create_agent(
        world.owner, world, event={"type": "item_added", "project_id": world.general}
    )
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    await post(world.owner, channel, "Seen it myself.")
    await run_due()
    assert await db.scalar(select(func.count()).where(MemoryItem.source_type == "messaging"))
    assert await agent_runs(world.owner, created) == []

    connection = await create_connection(world.admin, world.acme)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Outages",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"text_contains": "OUTAGE"},
        action={"type": "summarise"},
    )
    url = "https://tracker.example.com/notes/1"
    db.add(
        AutomationOutboundWrite(
            workspace_id=uuid.UUID(world.acme),
            rule_id=uuid.UUID(rule["id"]),
            connection_id=uuid.UUID(connection["id"]),
            url=url,
        )
    )
    await db.commit()

    async def imported(address: str) -> None:
        await memory.upsert_source_item(
            db,
            connection_id=uuid.UUID(connection["id"]),
            project_id=uuid.UUID(world.general),
            level_rank=0,
            source_type="github",
            item=SourceItem(external_id=address, title="Note", body="A note.", url=address),
        )
        await db.commit()

    await imported(url)
    assert await agent_runs(world.owner, created) == []
    await imported("https://tracker.example.com/notes/2")
    [run] = await agent_runs(world.owner, created)
    assert run["trigger"] == "event"
