"""The assistant in conversations with the real answering engine (``syna.ask.mentions``) and the
fake model provider: what every current reader can read, nothing more, and a calm reply for
every outcome that is not an answer."""

import subprocess
import sys
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits
from syna.ask import mentions
from syna.automations.models import AutomationRun
from syna.memory.models import MemoryItem
from syna.messaging import assistant, previews, tasks

from .ask_support import install_models
from .automation_support import create_rule, run_due, runs_of, waiting_jobs
from .automation_support import rules as list_rules
from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, post
from .search_support import note, run_jobs
from .test_guests import invite_guest
from .test_messaging_assistant import ASK, answer_all, thread
from .test_messaging_previews import Site
from .test_notification_authors import kinds, wants_everything

SECRET = "the launch moves to the ninth of March"


@pytest.fixture(autouse=True)
def engine() -> None:
    previous = assistant.register_responder(mentions.respond)
    assistant.person_limiter.clear()
    assistant.conversation_limiter.clear()
    yield
    assistant.register_responder(previous)


async def reply_to(actor: Actor, question: dict) -> dict:
    [reply] = await thread(actor.client, question)
    return reply


def test_the_api_and_the_worker_register_the_engine() -> None:
    """Each process answers mentions wherever their job runs, without a test registering it."""
    check = (
        "; from syna.messaging import assistant; from syna.ask import mentions; "
        "assert assistant._responder is mentions.respond"
    )
    for start in ("from syna import jobs; jobs.load_tasks()", "import syna.main"):
        done = subprocess.run(
            [sys.executable, "-c", start + check], capture_output=True, text=True, timeout=120
        )
        assert done.returncode == 0, done.stderr[-2000:]


async def test_an_answer_cites_what_every_reader_can_read(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    item = await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    item_id = item.id
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "answered"
    reply = await reply_to(world.viewer, question)
    assert reply["author_kind"] == "assistant"
    assert reply["author_id"] is None
    assert SECRET in reply["body"]
    assert f"[[memory:{item_id}]]" in reply["body"]
    assert {"type": "memory", "id": str(item_id)} in reply["mentions"]
    # Every reader opens the source with their own access.
    references = await world.viewer.client.get(f"/messages/{reply['id']}/references")
    assert references.json()["citations"][0]["item"]["state"] == "available"
    # The question reaches the model only as the delimited question of the prompt.
    [prompt] = fake.prompts()
    assert "\nwhen is the launch?\n</question-" in prompt
    assert "[[syna]]" not in prompt


async def test_one_reader_without_access_to_the_only_source_leaves_it_not_covered(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    # Internal: the viewer (clearance 0) reads the channel but not the note.
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=10)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "not_covered"
    reply = await reply_to(world.editor, question)
    assert reply["body"] == assistant.REPLIES["not_covered"]
    assert reply["mentions"] == []
    assert not any(SECRET in prompt for prompt in fake.prompts())


async def test_a_guest_among_the_readers_leaves_nothing_in_common(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "partners", level_rank=0)
    await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "not_covered"
    assert (await reply_to(world.editor, question))["body"] == assistant.REPLIES["not_covered"]
    assert not any(SECRET in prompt for prompt in fake.prompts())


async def test_without_a_chat_model_the_reply_says_so_and_cites_nothing(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch, chat=False)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "no_model"
    reply = await reply_to(world.editor, question)
    assert reply["body"] == assistant.REPLIES["no_model"]
    assert reply["mentions"] == []
    assert fake.calls() == []


async def test_a_failing_provider_gets_a_calm_reply(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    fake.status = 500
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "provider_error"
    assert (await reply_to(world.editor, question))["body"] == assistant.REPLIES["provider_error"]


async def test_an_answer_from_content_above_the_channel_level_stays_out_of_the_memory(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=10)
    await run_jobs()
    # Public level, but only people cleared for Internal read it: the answer may use the note.
    channel = await create_channel(
        world.editor, world.general, "core", is_private=True, level_rank=0
    )
    assert (await add_member(world.editor, channel, world.admin)).status_code == 200
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "answered"
    assert request.level_rank == 10
    assert SECRET in (await reply_to(world.admin, question))["body"]
    await tasks.sync_memory.func(conversation_id=channel["id"])
    item = await db.scalar(
        select(MemoryItem).where(MemoryItem.external_id == f"thread:{question['id']}")
    )
    await db.commit()
    assert item is not None
    assert item.level_rank == 0
    assert SECRET not in item.body
    assert "when is the launch?" in item.body


async def test_the_answer_notifies_the_asker_only(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    await join(world.viewer, channel)
    await join(world.admin, channel)
    await wants_everything(world.admin, channel)
    await post(world.viewer, channel, ASK)
    before = {actor.id: await kinds(actor) for actor in (world.admin, world.editor)}
    [request] = await answer_all(db)

    assert request.outcome == "answered"
    assert await kinds(world.viewer) == ["thread_reply"]
    assert {actor.id: await kinds(actor) for actor in (world.admin, world.editor)} == before


async def test_past_the_daily_budget_the_reply_says_so_without_a_model_call(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    monkeypatch.setattr(limits, "ASSISTANT_ANSWERS_PER_DAY", 1)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    await post(world.editor, channel, ASK)
    await answer_all(db)
    calls = len(fake.calls())
    question = await post(world.viewer, channel, ASK)
    requests = await answer_all(db)

    assert [request.outcome for request in requests] == ["answered", "over_budget"]
    assert (await reply_to(world.viewer, question))["body"] == assistant.REPLIES["over_budget"]
    assert len(fake.calls()) == calls


async def test_an_answer_carries_no_address_and_nothing_is_fetched_for_it(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site()
    monkeypatch.setattr(previews, "client", site.client)
    fake = install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    fake.reply = "Read https://example.com/from-the-assistant first [1]."
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    question = await post(world.editor, channel, ASK)
    [request] = await answer_all(db)
    assert request.outcome == "answered"
    reply = await reply_to(world.viewer, question)
    # Addresses a model writes are taken out of an answer; what is left is never fetched,
    # neither by what posting the answer enqueued nor by a refresh asked for it.
    assert "example.com" not in reply["body"]
    await run_due()
    await previews.refresh(uuid.UUID(reply["id"]))
    assert site.requests == []
    assert (await reply_to(world.viewer, question))["link_previews"] == []


async def test_an_answer_triggers_no_rule(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    # The default rules leave conversations alone; this one follows them.
    await list_rules(world.admin, world.acme)
    log = await create_channel(world.admin, world.general, "log", level_rank=10)
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Echo",
        trigger={"type": "memory_item", "debounce_seconds": 0},
        conditions={"source_types": ["messaging"]},
        action={"type": "notify", "conversation_id": log["id"]},
    )
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    await post(world.editor, channel, ASK)
    # The question is mirrored and matched before the answer comes.
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name = :task"),
        {"task": assistant.ANSWER_TASK},
    )
    await db.commit()
    await run_due()
    await run_due()
    assert len(await runs_of(rule["id"])) == 1

    [request] = await answer_all(db)
    assert request.outcome == "answered"
    await run_due()
    await run_due()
    bodies = list(
        await db.scalars(
            select(MemoryItem.body).where(MemoryItem.connection_id == uuid.UUID(channel["id"]))
        )
    )
    await db.commit()
    # The question is mirrored; the answer never is.
    assert any("when is the launch?" in body for body in bodies)
    assert not any(SECRET in body for body in bodies)
    assert len(await runs_of(rule["id"])) == 1
    assert await waiting_jobs() == []
    # No other rule, the default ones among them, ran on what the conversation added.
    ran = await db.scalars(
        select(AutomationRun.rule_id).where(
            AutomationRun.target_id.in_(
                select(MemoryItem.id).where(MemoryItem.source_type == "messaging")
            )
        )
    )
    assert set(ran) <= {uuid.UUID(rule["id"])}
    await db.commit()


async def set_ceiling(owner: Actor, workspace_id: str, rank: int | None) -> None:
    response = await owner.client.patch(
        f"/workspaces/{workspace_id}/settings", json={"external_processing_max_rank": rank}
    )
    assert response.status_code == 200, response.text


async def test_a_question_above_the_ceiling_reaches_no_provider(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    await set_ceiling(world.owner, world.acme, 10)
    channel = await create_channel(world.admin, world.general, "board", level_rank=20)
    question = await post(world.admin, channel, "[[syna]] zanzibar acquisition launch?")
    [request] = await answer_all(db)

    assert request.outcome == "above_ceiling"
    reply = await reply_to(world.admin, question)
    assert reply["body"] == assistant.REPLIES["above_ceiling"]
    assert reply["mentions"] == []
    # Neither embedded nor sent to the chat model.
    assert not fake.sent("zanzibar")
    assert fake.requests == []


async def test_a_question_within_the_ceiling_carries_the_level_of_its_conversation(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna import llm

    fake = install_models(monkeypatch)
    await note(db, world.owner, world.general, "Launch", SECRET, level_rank=0)
    await run_jobs()
    await set_ceiling(world.owner, world.acme, 20)
    levels: list[tuple[str, int]] = []
    embed, stream = llm.embed, llm.stream

    async def spy_embed(*args, **kwargs):
        levels.append(("embed", kwargs["max_level_rank"]))
        return await embed(*args, **kwargs)

    async def spy_stream(*args, **kwargs):
        levels.append(("chat", kwargs["max_level_rank"]))
        return await stream(*args, **kwargs)

    monkeypatch.setattr(llm, "embed", spy_embed)
    monkeypatch.setattr(llm, "stream", spy_stream)
    channel = await create_channel(world.admin, world.general, "board", level_rank=20)
    await post(world.admin, channel, ASK)
    [request] = await answer_all(db)

    assert request.outcome == "answered"
    assert fake.prompts()
    assert ("chat", 20) in levels
    assert all(rank == 20 for _, rank in levels)
