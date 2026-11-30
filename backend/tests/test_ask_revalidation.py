"""What reaches a model is checked again right before it is called.

Retrieval, the ceiling check and the rewriting of a follow-up take a while,
during which a level, a membership, the trash or the credential may change.
Each test makes such a change at a fixed point of the request (a hook around
retrieval or around loading the conversation), never by timing.
"""

import json
import uuid
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import conversations
from syna.ask import service as ask_service
from syna.ask.models import AskTurn
from syna.auth import service as auth_service
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.search import service as search
from syna.workspaces.models import MembershipStatus, WorkspaceMember

from .ask_support import FAST_MODEL, FakeChat, ask, install_models
from .conftest import Api, World
from .search_support import note, run_jobs
from .test_ask import set_ceiling

Change = Callable[[AsyncSession], Awaitable[None]]


def prompted(fake: FakeChat, fragment: str) -> bool:
    """Whether some text reached a completion (the documents themselves were embedded)."""
    return any(fragment in json.dumps(body) for body in fake.requests)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


def after_retrieval(monkeypatch: pytest.MonkeyPatch, change: Change) -> None:
    """Commit ``change`` once the first retrieval of the question is over."""
    original, done = search.retrieve, []

    async def retrieve(*args, **kwargs):
        passages = await original(*args, **kwargs)
        if not done:
            done.append(True)
            async with SessionLocal() as session:
                await change(session)
                await session.commit()
        return passages

    monkeypatch.setattr(search, "retrieve", retrieve)


def after_shared_retrieval(monkeypatch: pytest.MonkeyPatch, change: Change) -> None:
    original, done = search.retrieve_shared, []

    async def retrieve_shared(*args, **kwargs):
        passages = await original(*args, **kwargs)
        if not done:
            done.append(True)
            async with SessionLocal() as session:
                await change(session)
                await session.commit()
        return passages

    monkeypatch.setattr(search, "retrieve_shared", retrieve_shared)


@pytest.fixture
async def falcons(db: AsyncSession, world: World, fake: FakeChat) -> dict[str, uuid.UUID]:
    public = await note(
        db, world.owner, world.general, "Falcon public", "The falcon is grey.", level_rank=0
    )
    internal = await note(
        db,
        world.owner,
        world.general,
        "Falcon internal",
        "The falcon nests at gate 4471.",
        level_rank=10,
    )
    await run_jobs()
    return {"public": public.id, "internal": internal.id}


async def test_a_level_raised_during_retrieval_keeps_the_passage_from_the_model(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    async def raise_level(session: AsyncSession) -> None:
        await memory.raise_level(session, world.owner.principal, falcons["internal"], 20)

    after_retrieval(monkeypatch, raise_level)

    turn = await ask(world.editor.client, "falcon internal", workspace_id=world.acme)

    assert not prompted(fake, "4471")
    assert "4471" not in str(turn)
    assert {source["title"] for source in turn["sources"]} <= {"Falcon public"}


async def test_a_level_raised_above_the_ceiling_during_retrieval_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    await set_ceiling(world, 10)

    async def raise_level(session: AsyncSession) -> None:
        # The owner still reads it: only the ceiling keeps it from the provider.
        await memory.raise_level(session, world.owner.principal, falcons["internal"], 30)

    after_retrieval(monkeypatch, raise_level)

    turn = await ask(world.owner.client, "falcon internal", workspace_id=world.acme)

    assert not prompted(fake, "4471")
    assert turn["ceiling_limited"] is True


async def test_an_item_trashed_during_retrieval_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    async def trash(session: AsyncSession) -> None:
        await memory.trash_item(session, world.owner.principal, falcons["internal"])

    after_retrieval(monkeypatch, trash)

    await ask(world.owner.client, "falcon internal", workspace_id=world.acme)

    assert not prompted(fake, "4471")


async def test_a_member_suspended_during_retrieval_gets_no_answer(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    async def suspend(session: AsyncSession) -> None:
        await session.execute(
            update(WorkspaceMember)
            .where(WorkspaceMember.user_id == world.editor.id)
            .values(status=MembershipStatus.SUSPENDED)
        )

    after_retrieval(monkeypatch, suspend)

    turn = await ask(world.editor.client, "falcon", workspace_id=world.acme)

    assert fake.calls() == []
    assert turn["outcome"] == "not_covered"


async def test_a_token_revoked_during_retrieval_gets_no_answer(
    api: Api, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    client, token = await api.token(world.owner)

    async def revoke(session: AsyncSession) -> None:
        await auth_service.delete_access_token(session, world.owner.id, uuid.UUID(token["id"]))

    after_retrieval(monkeypatch, revoke)

    turn = await ask(client, "falcon", workspace_id=world.acme)

    assert fake.calls() == []
    assert turn["outcome"] == "not_covered"
    assert turn["answer"] == ask_service.NOT_COVERED_TEXT


async def test_a_shared_answer_drops_what_a_reader_lost_meanwhile(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    async def lower(session: AsyncSession) -> None:
        await session.execute(
            update(WorkspaceMember)
            .where(WorkspaceMember.user_id == world.editor.id)
            .values(clearance_rank=0)
        )

    after_shared_retrieval(monkeypatch, lower)

    result = await ask_service.answer_shared(
        db,
        [world.owner.principal, world.editor.principal],
        "falcon internal",
        workspace_id=uuid.UUID(world.acme),
    )

    assert not prompted(fake, "4471")
    assert "4471" not in (result.answer or "")
    assert all(source.passage.item_id != falcons["internal"] for source in result.sources)


@pytest.mark.parametrize("lower_clearance", [False, True])
async def test_a_follow_up_leaves_out_an_answer_its_asker_lost_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    fake: FakeChat,
    falcons: dict,
    lower_clearance: bool,
) -> None:
    first = await ask(world.editor.client, "falcon internal", workspace_id=world.acme)
    assert "4471" in first["answer"]
    original = conversations.history

    async def history(session, principal, conversation):
        loaded = await original(session, principal, conversation)
        async with SessionLocal() as other:
            if lower_clearance:
                await memory.lower_level(other, world.owner.principal, falcons["internal"], 0)
                await other.execute(
                    update(WorkspaceMember)
                    .where(
                        WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                        WorkspaceMember.user_id == world.editor.id,
                    )
                    .values(clearance_rank=0)
                )
            else:
                await memory.raise_level(other, world.owner.principal, falcons["internal"], 20)
            await other.commit()
        return loaded

    monkeypatch.setattr(conversations, "history", history)
    fake.rewrite = "where does the falcon nest"

    await ask(world.editor.client, "And where?", conversation_id=first["conversation_id"])

    [rewrite] = fake.prompts(FAST_MODEL)
    assert "4471" not in rewrite
    assert "falcon internal" in rewrite


# --- Earlier answers, replayed to rewrite a follow-up -----------------------------------


async def test_an_answer_whose_source_was_raised_above_the_ceiling_is_not_replayed(
    db: AsyncSession, world: World, fake: FakeChat, falcons: dict
) -> None:
    await set_ceiling(world, 10)
    first = await ask(world.owner.client, "falcon internal", workspace_id=world.acme)
    assert "4471" in first["answer"]
    # The owner still reads it, but it may no longer be sent to the provider.
    await memory.raise_level(db, world.owner.principal, falcons["internal"], 30)
    await db.commit()
    fake.rewrite = "where does the falcon nest"

    await ask(world.owner.client, "And where?", conversation_id=first["conversation_id"])

    [rewrite] = fake.prompts(FAST_MODEL)
    assert "falcon internal" in rewrite
    assert "4471" not in rewrite
    assert not prompted(fake, "4471 [1]")


async def test_a_replayed_answer_declares_the_current_level_of_its_sources(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcons: dict
) -> None:
    first = await ask(world.owner.client, "falcon internal", workspace_id=world.acme)
    await memory.raise_level(db, world.owner.principal, falcons["internal"], 30)
    await db.commit()
    declared = []
    original = ask_service.llm.complete

    async def complete(*args, **kwargs):
        declared.append(kwargs["max_level_rank"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(ask_service.llm, "complete", complete)
    fake.rewrite = "where does the falcon nest"

    await ask(world.owner.client, "And where?", conversation_id=first["conversation_id"])

    assert declared == [30]


# --- A follow-up rewritten from earlier answers ------------------------------------------


@pytest.fixture
async def gate(db: AsyncSession, world: World, fake: FakeChat) -> uuid.UUID:
    """An Acme note of level 10, and readable content of level 0 elsewhere."""
    code = await note(
        db, world.owner, world.general, "Gate code", "The gate code is 4471.", level_rank=10
    )
    await note(db, world.owner, world.general, "Falcon colour", "The falcon is grey.", level_rank=0)
    await note(
        db, world.owner, world.other_general, "Heron diet", "The heron eats fish.", level_rank=0
    )
    await run_jobs()
    return code.id


def record(monkeypatch: pytest.MonkeyPatch, name: str) -> list[dict]:
    """The keyword arguments of every call of ``syna.llm.<name>``."""
    calls, original = [], getattr(ask_service.llm, name)

    async def recorded(*args, **kwargs):
        calls.append({"input": args[0], **kwargs})
        return await original(*args, **kwargs)

    monkeypatch.setattr(ask_service.llm, name, recorded)
    return calls


async def test_a_rewritten_query_is_embedded_only_for_the_workspace_it_came_from(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, gate: uuid.UUID
) -> None:
    first = await ask(world.editor.client, "gate code")
    assert "4471" in first["answer"]
    embedded = record(monkeypatch, "embed")
    fake.rewrite = "where is the gate 4471"

    await ask(world.editor.client, "And where?", conversation_id=first["conversation_id"])

    rewritten = [call for call in embedded if "4471" in call["input"][0]]
    assert rewritten
    for call in rewritten:
        assert call["workspace_id"] == uuid.UUID(world.acme)
        assert call["max_level_rank"] == 10
    # Every other workspace searched by meaning with the asker's own words.
    others = [call for call in embedded if call["workspace_id"] != uuid.UUID(world.acme)]
    assert {call["input"][0] for call in others} <= {"And where?"}


async def test_a_rewritten_query_counts_in_the_level_of_the_answer(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, gate: uuid.UUID
) -> None:
    first = await ask(world.editor.client, "gate code", workspace_id=world.acme)
    streamed = record(monkeypatch, "stream")
    fake.rewrite = "what colour is the falcon"

    turn = await ask(
        world.editor.client, "And its colour?", conversation_id=first["conversation_id"]
    )

    assert turn["outcome"] == "answered"
    assert [source["title"] for source in turn["sources"]] == ["Falcon colour"]
    [call] = streamed
    assert call["max_level_rank"] == 10
    saved = await db.get(AskTurn, uuid.UUID(turn["id"]))
    assert saved.level_rank == 10


async def test_a_rewritten_query_is_not_given_to_the_model_of_another_workspace(
    world: World, fake: FakeChat, gate: uuid.UUID
) -> None:
    first = await ask(world.editor.client, "gate code")
    fake.rewrite = "what does the heron eat"

    turn = await ask(world.editor.client, "And then?", conversation_id=first["conversation_id"])

    assert [source["title"] for source in turn["sources"]] == ["Heron diet"]
    [_, prompt] = fake.prompts()
    assert "And then?" in prompt
    assert "what does the heron eat" not in prompt
