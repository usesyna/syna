"""What is made of the rows of a database, for people from outside: they read of a row only who
they may know of, wherever its text goes."""

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import event, update

from syna.ask.models import AskTurn
from syna.automations import actions
from syna.db import SessionLocal, engine
from syna.memory.models import MemoryItem
from syna.messaging.assistant import reader_principals
from syna.messaging.models import Conversation
from syna.search import service as search

from .ask_support import ask, ask_stream, install_models
from .automation_support import create_rule, install_model, run_due, runs_of
from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, update_row
from .messaging import create_channel
from .test_ask_agent import ScriptedAgent, agent
from .test_automations_approval import drafts, run
from .test_automations_living import add_block, content, living_blocks
from .test_ends import add, update_member
from .test_external_people import external
from .test_sharing import page

__all__ = ["agent", "external"]

HIDDEN = "quintilia"


class Tasks:
    """A database in Secret with a column of people, and somebody who leaves the project."""

    def __init__(self, world: World, gone: Actor, database: dict, who: dict) -> None:
        self.world, self.gone, self.database, self.who = world, gone, database, who

    async def row(self, title: str, *persons: Actor, **values) -> dict:
        named = [str(person.id) for person in persons]
        return await create_row(
            self.world.owner, self.database, title, values={self.who["id"]: named, **values}
        )

    async def leaves(self) -> None:
        """From here on, the external person may not know of them."""
        answer = await update_member(self.world, self.gone, all_projects=False, projects=[])
        assert answer.is_success, answer.text

    async def mirror(self, title: str) -> str:
        listed = await self.world.owner.client.get("/memory/items", params={"kind": "page"})
        return next(one["id"] for one in listed.json()["items"] if one["title"] == title)


@pytest.fixture
async def tasks(world: World, api: Api, external: Actor) -> Tasks:
    gone = await api.join(world.owner, world.acme, f"{HIDDEN}@example.com", clearance_rank=10)
    assert (await add(world, gone, world.secret)).status_code == 201
    database = await create_database(world.owner, world.secret, "Tasks", level_rank=0)
    return Tasks(world, gone, database, await add_property(world.owner, database, "Who", "person"))


async def hits(reader: Actor, query: str) -> list[dict]:
    answer = await reader.client.get("/search", params={"q": query})
    assert answer.status_code == 200, answer.text
    return answer.json()["hits"]


async def titles(reader: Actor, query: str) -> list[str]:
    return sorted(hit["title"] for hit in await hits(reader, query))


async def test_a_page_digest_of_an_external_person_names_who_they_know(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await tasks.leaves()
    await run_due()
    model = install_model(monkeypatch)
    editor = {"project_id": world.secret, "role": "editor"}
    assert (await update_member(world, external, projects=[editor])).is_success
    target = await page(external, world.secret, "Digest", level_rank=0)
    rule = await create_rule(
        external,
        world.acme,
        name="News",
        project_id=world.secret,
        trigger={"type": "manual"},
        action={"type": "digest", "target": "page", "page_id": target["id"]},
    )
    tried = await external.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})
    assert tried.status_code == 200, tried.text
    assert (await external.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    assert [one.status for one in await runs_of(rule["id"])] == ["succeeded"]
    assert len(model.prompts) == 2
    for prompt in model.prompts:
        assert "Paint the fence" in prompt
        assert HIDDEN not in prompt.lower()


async def test_a_channel_digest_names_who_all_its_readers_know(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    model = install_model(monkeypatch)
    channel = await create_channel(world.owner, world.secret, "weekly", level_rank=0)
    action = {"type": "digest", "target": "channel", "conversation_id": channel["id"]}
    fields = {"project_id": world.secret, "trigger": {"type": "manual"}}
    rule = await create_rule(world.owner, world.acme, name="Now", action=action, **fields)
    approval = {"approver_id": str(world.owner.id), "valid_hours": 48}
    waiting = await create_rule(
        world.owner, world.acme, name="Later", action=action | {"approval": approval}, **fields
    )
    # Everybody who reads the channel knows them.
    await run(world.owner, waiting)
    assert HIDDEN in model.prompts.pop().lower()
    model.bodies.clear()
    await tasks.leaves()

    # What was written while they did is not published now.
    [draft] = await drafts(waiting)
    answer = await world.owner.client.post(f"/me/inbox/publications/{draft.id}/approve")
    assert answer.json()["state"] == "failed", answer.text
    assert answer.json()["reason"] == "sources_changed"

    await run(world.owner, rule)
    [prompt] = model.prompts
    assert "Paint the fence" in prompt
    assert HIDDEN not in prompt.lower()
    assert [one.status for one in await runs_of(rule["id"])] == ["succeeded"]
    # A new draft is written for who reads it now, and goes out.
    await tasks.row("Paint the door", world.editor, tasks.gone)
    await run_due()
    await run(world.owner, waiting)
    assert HIDDEN not in model.prompts[-1].lower()
    [_, draft] = await drafts(waiting)
    assert draft.state == "pending"
    answer = await world.owner.client.post(f"/me/inbox/publications/{draft.id}/approve")
    assert (answer.status_code, answer.json().get("state")) == (200, "published"), answer.text


async def test_a_channel_digest_waits_for_nobody_who_came_meanwhile(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    model = install_model(monkeypatch)
    channel = await create_channel(world.owner, world.secret, "weekly", level_rank=0)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Now",
        project_id=world.secret,
        trigger={"type": "manual"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    asked, done = actions.ask, []

    async def meanwhile(*args, **kwargs):
        answer = await asked(*args, **kwargs)
        if not done:
            done.append(await tasks.leaves())
        return answer

    monkeypatch.setattr(actions, "ask", meanwhile)
    await run(world.owner, rule)
    # The first text, which names them, is dropped; whatever follows is written again.
    assert HIDDEN in model.prompts[0].lower()
    messages = await world.owner.client.get(f"/conversations/{channel['id']}/messages")
    assert len(messages.json()["items"]) == len(model.prompts) - 1


async def test_the_summary_of_a_row_is_left_out(
    world: World, tasks: Tasks, external: Actor
) -> None:
    row = await tasks.row("Paint the fence", world.editor, tasks.gone)
    await tasks.leaves()
    await run_due()
    mirror = await tasks.mirror("Paint the fence")
    await update_row(world.owner, row, {tasks.who["id"]: [str(world.editor.id)]})
    await run_due()
    async with SessionLocal() as session:
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == uuid.UUID(mirror))
            .values(summary="Quintilia repairs the zanzibar gate")
        )
        await session.commit()
        from syna.search import indexing

        await indexing.index_item(session, uuid.UUID(mirror))
        await session.commit()
    where = f"/memory/items/{mirror}"
    assert "Quintilia" in (await world.owner.client.get(where)).text
    assert await titles(world.owner, "zanzibar") == ["Paint the fence"]
    assert "Quintilia" not in (await external.client.get(where)).text
    assert await titles(external, "zanzibar") == []
    assert await titles(external, "fence") == ["Paint the fence"]


@pytest.mark.parametrize("mode", ["answer", "sources_only"])
async def test_a_saved_answer_is_kept_from_who_no_longer_knows_whom_it_names(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    chat = install_models(monkeypatch)
    row = await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    question = {"question": "Who paints the fence?", "workspace_id": world.acme, "mode": mode}
    told = await ask(external.client, **question)
    assert HIDDEN in json.dumps(told).lower()
    where = f"/ask/conversations/{told['conversation_id']}"
    assert HIDDEN in (await external.client.get(where)).text.lower()
    # Gone from the row too: its text of now hides nothing.
    await update_row(world.owner, row, {tasks.who["id"]: [str(world.editor.id)]})
    await run_due()
    assert HIDDEN in (await external.client.get(where)).text.lower()
    await tasks.leaves()
    assert HIDDEN not in (await external.client.get(where)).text.lower()
    chat.requests.clear()
    await ask(external.client, **question, conversation_id=told["conversation_id"])
    assert HIDDEN not in str(chat.requests).lower()


async def test_whom_an_answer_names_is_kept_as_the_model_read_it(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.ask import service

    install_models(monkeypatch)
    row = await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    generate = service._generate

    async def meanwhile(*args, **kwargs):
        await update_row(world.owner, row, {tasks.who["id"]: [str(world.editor.id)]})
        await run_due()
        async for one in generate(*args, **kwargs):
            yield one

    monkeypatch.setattr(service, "_generate", meanwhile)
    told = await ask(external.client, "Who paints the fence?", workspace_id=world.acme)
    assert HIDDEN in json.dumps(told).lower()
    where = f"/ask/conversations/{told['conversation_id']}"
    await tasks.leaves()
    assert HIDDEN not in (await external.client.get(where)).text.lower()

    # Asked again, the answer names nobody they may not know of: it stays.
    monkeypatch.setattr(service, "_generate", generate)
    question = {"workspace_id": world.acme, "conversation_id": told["conversation_id"]}
    again = await ask(external.client, "Who paints the fence?", **question)
    assert again["answer"]
    turns = (await external.client.get(where)).json()["turns"]
    assert [turn["withheld"] for turn in turns] == [True, False]
    assert turns[1]["answer"] == again["answer"]


async def test_a_page_digest_names_who_all_its_readers_know(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await tasks.leaves()
    await run_due()
    model = install_model(monkeypatch)
    for level in (0, 20):
        target = await page(world.owner, world.secret, f"Digest {level}", level_rank=level)
        action = {"type": "digest", "target": "page", "page_id": target["id"]}
        rule = await create_rule(
            world.owner,
            world.acme,
            name=f"News {level}",
            project_id=world.secret,
            trigger={"type": "manual"},
            action=action,
        )
        tried = await world.owner.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})
        assert tried.status_code == 200, tried.text
        await run(world.owner, rule)
        assert [one.status for one in await runs_of(rule["id"])] == ["succeeded"]
    # The second page is above what the external person reads.
    assert [HIDDEN in one.lower() for one in model.prompts] == [False, False, True, True]


async def test_a_living_block_names_who_all_the_readers_of_its_page_know(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    model = install_model(monkeypatch)
    blocks = []
    for level in (0, 20):
        target = await page(world.owner, world.secret, f"Fence {level}", level_rank=level)
        blocks.append((target, await add_block(world.owner, target, "Who paints the fence?")))
        await run_due()
    assert model.prompts
    assert all(HIDDEN in prompt.lower() for prompt in model.prompts)
    model.bodies.clear()

    asked, done = actions.ask, []

    async def meanwhile(*args, **kwargs):
        answer = await asked(*args, **kwargs)
        if not done and kwargs["feature"] == "automation.living_block":
            done.append(await tasks.leaves())
        return answer

    # They leave while the model writes: what it wrote is dropped, and written again.
    monkeypatch.setattr(actions, "ask", meanwhile)
    model.replies = [
        lambda body: {
            "statements": [{"text": "Quintilia does.", "source_ids": model.source_ids(body)}]
        }
    ]
    target, rule = blocks[0]
    await run(world.owner, rule)
    assert HIDDEN in model.prompts[0].lower()
    [block] = living_blocks((await content(world.owner, target))["content"])
    assert HIDDEN not in block["body"].lower()
    assert "on track" in block["body"]
    model.bodies.clear()
    for _, rule in blocks:
        tried = await world.owner.client.post(f"/automation-rules/{rule['id']}/dry-run", json={})
        assert tried.status_code == 200, tried.text
        await run(world.owner, rule)
        assert (await runs_of(rule["id"]))[-1].status == "succeeded"
    # The second page is above what the external person reads.
    assert [HIDDEN in one.lower() for one in model.prompts] == [False, False, True, True]
    assert all("Paint the fence" in prompt for prompt in model.prompts)


@pytest.mark.parametrize("tool", ["search", "get_row"])
async def test_an_agent_keeps_whom_a_row_named_when_it_read_it(
    world: World,
    tasks: Tasks,
    external: Actor,
    agent: ScriptedAgent,
    tool: str,
) -> None:
    row = await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    only_editor = {tasks.who["id"]: [str(world.editor.id)]}
    call = (tool, {"query": "fence"} if tool == "search" else {"id": row["id"]})
    question = {"workspace_id": world.acme, "mode": "agent"}

    async def asks(reply: str, **fields) -> dict:
        agent.script = [("", [call]), reply]
        asked = "Who paints the fence?"
        name, told = (await ask_stream(external.client, asked, **question, **fields))[-1]
        assert (name, told["mode"], told["outcome"]) == ("result", "agent", "answered"), told
        return told

    told = await asks("Quintilia and the editor [1].")
    assert HIDDEN in str(agent.requests).lower()
    where = f"/ask/conversations/{told['conversation_id']}"
    async with SessionLocal() as session:
        turn = await session.get_one(AskTurn, uuid.UUID(told["id"]))
        named = [entry["people"] for entry in turn.provenance if "people" in entry]
    assert named
    assert all(str(tasks.gone.id) in people for people in named)

    # Off the row, then unknown to the reader: the answer that names them is theirs no more.
    await update_row(world.owner, row, only_editor)
    await run_due()
    assert HIDDEN in (await external.client.get(where)).text.lower()
    await tasks.leaves()
    assert HIDDEN not in (await external.client.get(where)).text.lower()
    again = await asks("The editor [1].", conversation_id=told["conversation_id"])
    turns = (await external.client.get(where)).json()["turns"]
    assert [turn["withheld"] for turn in turns] == [True, False]
    assert turns[1]["answer"] == again["answer"]


async def test_an_answer_that_names_nobody_hidden_stays(
    world: World, tasks: Tasks, external: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their name in the middle of the passage: what is left is not the text stored."""
    install_models(monkeypatch)
    note = await add_property(world.owner, tasks.database, "Note", "text")
    row = await tasks.row(
        "Paint the fence", tasks.gone, world.editor, **{note["id"]: "Bring the ladder"}
    )
    await tasks.leaves()
    await run_due()
    told = await ask(external.client, "Who paints the fence?", workspace_id=world.acme)
    assert HIDDEN not in json.dumps(told).lower()
    where = f"/ask/conversations/{told['conversation_id']}"

    async def shown() -> dict:
        [turn] = (await external.client.get(where)).json()["turns"]
        assert "ladder" in turn["answer"]
        [source] = turn["sources"]
        return source

    source = await shown()
    assert source["changed_since"] is False
    assert source["dated_at"] is not None
    assert source["dated_at"][:4] == str(date.today().year)
    await update_row(world.owner, row, {note["id"]: "Bring the bucket"})
    await run_due()
    assert (await shown())["changed_since"] is True


async def test_the_review_of_an_untitled_row_says_nothing_of_its_values(
    world: World, tasks: Tasks, external: Actor
) -> None:
    await tasks.row("", world.editor, tasks.gone)
    await tasks.leaves()
    await run_due()
    listed = await world.owner.client.get("/memory/items", params={"kind": "page"})
    mirror = next(one["id"] for one in listed.json()["items"] if not one["title"])
    editor = {"project_id": world.secret, "role": "editor"}
    assert (await update_member(world, external, projects=[editor])).is_success
    where = f"/memory/items/{mirror}/reports"
    answer = await world.owner.client.post(where, json={"reason": "wrong"})
    assert answer.status_code == 201, answer.text
    home = await external.client.get("/me/home", params={"workspace_id": world.acme})
    assert home.status_code == 200, home.text
    assert mirror in home.text
    assert "Untitled" in home.text
    assert HIDDEN not in home.text.lower()


async def test_a_long_row_is_found_with_the_passage_that_answers(
    world: World, tasks: Tasks, external: Actor
) -> None:
    note = await add_property(world.owner, tasks.database, "Note", "text")
    filler = " ".join(f"word{number}" for number in range(700))
    text = f"A fence. {filler} The fence needs green paint for the fence."
    await tasks.row("Garden", tasks.gone, world.editor, **{note["id"]: text})
    await tasks.leaves()
    await run_due()
    for query in ("fence paint or fence", '"green paint" or fence'):
        [hit] = await hits(external, query)
        assert "green" in json.dumps(hit["snippet"]), hit
        [same] = await hits(world.owner, query)
        assert "green" in json.dumps(same["snippet"])
    # Not one of the chunks stored: it names none, and has the rank of the last of its item.
    async with SessionLocal() as session:
        for reader, stored in ((external, False), (world.owner, True)):
            asked = {"workspace_ids": [uuid.UUID(world.acme)], "k": 5}
            found = await search.retrieve(session, reader.principal, "fence paint", **asked)
            assert [one.chunk_id is not None for one in found] == [stored] * len(found)
            assert found


async def test_a_word_left_out_does_not_tell_who_is_named(
    world: World, tasks: Tasks, external: Actor
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await tasks.leaves()
    await run_due()
    assert await titles(world.owner, "fence -Quintilia") == []
    for left_out in ("-Quintilia", '-"Quintilia"', "\u2013Quintilia"):
        assert await titles(external, f"fence {left_out}") == ["Paint the fence"]
    assert await titles(external, "fence -paint") == []
    # Nor does it stop leaving out what they read as it is stored.
    await tasks.row("Paint the gate", world.editor)
    note = {"project_id": world.secret, "title": "Paint for the gate", "body": "Green"}
    for title in (note["title"], "The gate"):
        made = await world.owner.client.post("/memory/items", json=note | {"title": title})
        assert made.status_code == 201, made.text
    await run_due()
    assert len(await titles(external, "gate")) == 3
    assert await titles(external, "gate -paint") == ["The gate"]


async def test_a_channel_of_many_costs_one_look(
    world: World, api: Api, tasks: Tasks, monkeypatch: pytest.MonkeyPatch, external: Actor
) -> None:
    await tasks.row("Paint the fence", world.editor, tasks.gone)
    await run_due()
    # Nobody in the channel is from outside.
    assert (await update_member(world, external, is_external=False)).is_success
    channel = await create_channel(world.owner, world.secret, "many", level_rank=0)

    spent: list[int] = []

    async def looks() -> int:
        seen: list[str] = []
        every: list[str] = []

        def count(conn, cursor, statement, parameters, context, executemany) -> None:
            if "workspace_members.is_external" in statement:
                seen.append(statement)
            every.append(statement)

        async with SessionLocal() as session:
            conversation = await session.get(Conversation, uuid.UUID(channel["id"]))
            event.listen(engine.sync_engine, "before_cursor_execute", count)
            try:
                readers = await reader_principals(session, conversation)
                spent.append(len(every))
                found = await search.retrieve_shared(
                    session, readers, "fence", workspace_id=uuid.UUID(world.acme), k=5
                )
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", count)
            assert [HIDDEN in one.text.lower() for one in found] == [True]
        assert len(readers) >= 3
        return len(seen)

    few = await looks()
    for number in range(4):
        one = await api.join(world.owner, world.acme, f"m{number}@example.com", clearance_rank=10)
        assert (await add(world, one, world.secret)).status_code == 201
    assert await looks() == few == 1
    assert spent[0] == spent[1]
