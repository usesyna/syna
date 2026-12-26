"""Ask Syna: grounded answers, citations, streaming, follow-ups, degraded modes, the ceiling."""

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.agents import writing
from syna.ask import proposals, service
from syna.ask import router as ask_router
from syna.ask.models import AskTurn
from syna.ask.schemas import AskRequest
from syna.automations import actions
from syna.home import briefing
from syna.imports import plan, tables
from syna.llm import middleware
from syna.llm.models import LlmUsage
from syna.llm.types import LlmCall
from syna.memory import service as memory
from syna.messaging import catch_up
from syna.pages import markdown
from syna.workspaces import trash
from syna.workspaces.models import Project

from .ask_support import CHAT_MODEL, FAST_MODEL, FakeChat, ask, ask_stream, install_models
from .conftest import World
from .search_support import note, run_jobs

NEST = "The falcon nests on the north tower of the castle."
DIET = "The falcon eats mice and small birds caught in the fields."


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.fixture
async def falcon(db: AsyncSession, world: World, fake: FakeChat) -> dict[str, uuid.UUID]:
    items = {
        "nest": await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0),
        "diet": await note(db, world.owner, world.general, "Falcon diet", DIET, level_rank=0),
    }
    await run_jobs()
    return {name: item.id for name, item in items.items()}


async def test_a_grounded_answer_cites_its_sources(
    db: AsyncSession, world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "It nests on the north tower [1]."

    turn = await ask(world.viewer.client, "Where does the falcon nest?", workspace_id=world.acme)

    assert turn["outcome"] == "answered"
    assert turn["answer"] == "It nests on the north tower [1]."
    assert turn["withheld"] is False
    [source] = turn["sources"]
    assert source["number"] == 1
    assert source["state"] == "available"
    assert source["item_id"] == str(falcon["nest"])
    assert source["title"] == "Falcon nesting"
    assert source["excerpt"] == NEST
    assert (source["kind"], source["level_rank"], source["verified"]) == ("source", 0, False)
    assert source["chunk_id"]
    assert turn["model"] == CHAT_MODEL
    # The prompt held the sources and the question, with the rules in the system prompt.
    [body] = fake.calls()
    assert body["messages"][0]["role"] == "system"
    assert "[NOT_COVERED]" in body["messages"][0]["content"]
    assert NEST in body["messages"][1]["content"]
    assert "Where does the falcon nest?" in body["messages"][1]["content"]
    usage = (await db.scalars(select(LlmUsage).where(LlmUsage.feature == "ask.answer"))).one()
    assert (str(usage.workspace_id), usage.user_id) == (world.acme, world.viewer.id)


async def test_nothing_relevant_is_not_covered_without_a_model_call(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    turn = await ask(
        world.owner.client, "Refund policy for enterprise customers?", workspace_id=world.acme
    )

    assert turn["outcome"] == "not_covered"
    assert turn["answer"] == service.NOT_COVERED_TEXT
    assert turn["sources"] == []
    assert fake.calls() == []


async def test_insufficient_sources_end_as_not_covered(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "[NOT_COVERED]"

    turn = await ask(world.owner.client, "How old is the falcon?", workspace_id=world.acme)

    assert len(fake.calls()) == 1
    assert (turn["outcome"], turn["answer"], turn["sources"]) == (
        "not_covered",
        service.NOT_COVERED_TEXT,
        [],
    )


async def test_an_answer_without_a_valid_citation_is_not_grounded(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "Falcons usually live for about fifteen years [9]."

    turn = await ask(world.owner.client, "How long does a falcon live?", workspace_id=world.acme)

    assert turn["outcome"] == "not_covered"
    assert turn["answer"] == service.NOT_COVERED_TEXT


async def test_citations_of_sources_not_given_are_dropped(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "It nests on the tower [1][7]. It eats mice [2, 12]. It is fast [99]."

    turn = await ask(world.owner.client, "Tell me about the falcon", workspace_id=world.acme)

    assert turn["outcome"] == "answered"
    assert turn["answer"] == "It nests on the tower [1]. It eats mice [2]. It is fast."
    assert sorted(source["number"] for source in turn["sources"]) == [1, 2]


def test_the_output_filter_keeps_valid_citations_and_removes_links() -> None:
    cleaned = service.clean_answer(
        "See [the docs](https://evil.example/?d=secret) ![x](https://evil.example/p.png) "
        "and <https://evil.example/a> or https://evil.example/b or www.evil.example now [1, 1; 3] "
        "[4] [NOT_COVERED]",
        3,
    )

    assert cleaned.text == "See the docs and or or now [1, 3]"
    assert cleaned.cited == [1, 3]
    assert cleaned.dropped == 2


def test_the_output_filter_keeps_markdown_structure() -> None:
    raw = "## Plan\n\n- one [1]\n  - nested [2]\n\n| a | b |\n|---|---|\n| x  | y [1] |\n\n    code"
    cleaned = service.clean_answer(raw, 2)

    assert cleaned.text == raw.replace("x  |", "x |")
    assert cleaned.cited == [1, 2]


HOSTILE = [
    " " * 20_000 + "x",
    *(piece * 5_000 for piece in ("[", "![", "[](", "<a:", "a.", "[1,", "\n")),
]


@pytest.mark.parametrize("raw", HOSTILE, ids=lambda raw: repr(raw[:3]))
def test_no_text_of_a_model_takes_long_to_clean(raw: str) -> None:
    started = time.perf_counter()
    service.clean_answer(raw, 2)
    service._MARKER.match(raw)
    service._ABOUT.match(raw)
    service.remap_citations(raw, {1: 1})
    # The others that run on what models and people write.
    for expression in (
        writing.NOTE,
        writing._DELIMITER,
        catch_up._MARKERS,
        briefing._MARKERS,
        proposals._CITATION,
        actions._DELIMITER,
        plan._NOTION_ID,
        markdown._LINE_START,
    ):
        for text in (raw, f"-{raw}", f"<{raw}", "-" * 5_000 + "x"):
            expression.sub("", text)
    tables.linked_ids(raw)
    tables.linked_ids(f"({raw}")
    # Seconds or minutes before, a few hundredths now.
    assert time.perf_counter() - started < 3


@pytest.mark.parametrize("line", ["Five days [1]. ", "Five days [1].\n", "word" + " " * 40])
def test_a_long_answer_is_not_cleaned_again_with_each_piece(line: str) -> None:
    raw = line * (1_500 if "\n" in line else 200)
    streamed, given = service.StreamedAnswer(), ""
    started = time.perf_counter()
    for end in range(0, len(raw), 20):
        given += streamed.more(raw[:end], 1)
    if "\n" in line:
        assert time.perf_counter() - started < 5
    assert service.clean_answer(raw, 1).text.startswith(given)
    assert len(given) > len(service.clean_answer(raw, 1).text) * 0.9


def test_what_is_streamed_is_the_beginning_of_the_answer() -> None:
    raw = (
        "It nests [1]\n[9] near [the tower](https://evil.example)\n\n- one [2,\n3]\n"
        "- [NOT_COVERED] two ![x](https://evil.example/p.png)\n  - three [1; 7]\n\nEnd. [2]"
    )
    streamed, given = service.StreamedAnswer(), ""
    for end in range(len(raw) + 1):
        given += streamed.more(raw[:end], 3)
    assert "evil" not in given
    assert service.clean_answer(raw, 3).text.startswith(given)
    assert "three [1]" in given


def test_the_stream_holds_back_what_is_half_written() -> None:
    raw = "It nests [1] near [the tower](https://evil"
    end = service._stable_end(raw)

    assert raw[:end] == "It nests [1] near "
    assert service._stable_end("see https://evil.example/") == 3


async def test_the_stream_sends_start_tokens_then_the_saved_result(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.piece = 3
    fake.reply = (
        "It nests on the north tower [1]. Click [here](https://evil.example/?q=x) [5]. "
        "It eats mice [2]."
    )

    events_ = await ask_stream(
        world.owner.client, "Tell me about the falcon", project_id=world.general
    )

    names = [name for name, _ in events_]
    assert names[0] == "start"
    assert names[-1] == "result"
    assert set(names[1:-1]) == {"token"}
    start = events_[0][1]
    assert {source["title"] for source in start["sources"]} == {"Falcon nesting", "Falcon diet"}
    streamed = "".join(data["text"] for name, data in events_ if name == "token")
    result = events_[-1][1]
    assert result["answer"] == "It nests on the north tower [1]. Click here. It eats mice [2]."
    assert result["answer"].startswith(streamed.strip()) or streamed.startswith(result["answer"])
    assert "evil" not in streamed
    assert "[5]" not in streamed
    # The result is the saved turn.
    saved = await world.owner.client.get(f"/ask/conversations/{result['conversation_id']}")
    assert [turn["id"] for turn in saved.json()["turns"]] == [result["id"]]


async def test_a_stream_stops_when_a_source_project_is_trashed_after_retrieval(
    db: AsyncSession, world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "The falcon's north tower is the nesting site [1]."
    request = AskRequest(
        question="Where does the falcon nest?", workspace_id=uuid.UUID(world.acme), mode="answer"
    )
    response = await ask_router.ask_question_stream(request, world.editor.principal, db)
    body = response.body_iterator
    start = await anext(body)
    assert start.startswith(b"event: start")
    assert b"Falcon nesting" in start
    moved = await world.owner.client.post(
        f"/trash/project/{world.general}", json={"name": "General"}
    )
    assert moved.status_code == 200, moved.text
    remaining = [chunk async for chunk in body]
    [error] = remaining
    assert error.startswith(b"event: error")
    assert (await world.editor.client.get("/ask/conversations")).json()["total"] == 0


async def test_a_failure_in_the_middle_of_the_stream_ends_cleanly(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.reply = "It nests on the north tower of the castle, far from people [1]."
    fake.fail_after = 3

    events_ = await ask_stream(world.owner.client, "Where does the falcon nest?")

    name, result = events_[-1]
    assert name == "result"
    assert result["outcome"] == "provider_error"
    assert result["retryable"] is True
    assert result["answer"] is None
    assert result["sources"] == []


async def test_a_refused_call_is_a_provider_error(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    fake.status = 401

    turn = await ask(world.owner.client, "Where does the falcon nest?")

    assert (turn["outcome"], turn["retryable"]) == ("provider_error", False)


async def test_a_follow_up_is_rewritten_then_retrieved_again(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    def reply(prompt: str) -> str:
        asked = prompt.split("Question:")[1]
        wanted = "eats mice" if "eat" in asked else "nests"
        [number] = [n for n, _, text in FakeChat.sources_of(prompt) if wanted in text]
        return f"It {wanted} [{number}]."

    fake.reply = reply
    first = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    fake.rewrite = "What does the falcon eat?"

    second = await ask(
        world.owner.client, "And what does it eat?", conversation_id=first["conversation_id"]
    )

    [rewrite] = fake.prompts(FAST_MODEL)
    assert "Where does the falcon nest?" in rewrite
    assert "It nests [" in rewrite
    assert "And what does it eat?" in rewrite
    assert "What does the falcon eat?" in fake.prompts()[-1]
    assert second["outcome"] == "answered"
    assert second["conversation_id"] == first["conversation_id"]
    assert [source["title"] for source in second["sources"]] == ["Falcon diet"]
    detail = (await world.owner.client.get(f"/ask/conversations/{first['conversation_id']}")).json()
    assert [turn["question"] for turn in detail["turns"]] == [
        "Where does the falcon nest?",
        "And what does it eat?",
    ]


@pytest.mark.parametrize("query", ["Where is the falcon north tower?", "Cryptonym Zygomorph"])
async def test_project_trash_hides_rewritten_queries_and_purge_scrubs_them(
    db: AsyncSession, world: World, fake: FakeChat, falcon: dict[str, uuid.UUID], query: str
) -> None:
    fake.reply = "It nests on the north tower [1]."
    first = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    fake.rewrite = query
    follow_up = await ask(
        world.owner.client, "Anything else?", conversation_id=first["conversation_id"]
    )
    assert follow_up["query"] == query
    project_id = uuid.UUID(world.general)
    path = f"/trash/project/{project_id}"
    history = f"/ask/conversations/{first['conversation_id']}"
    assert (await world.owner.client.post(path, json={"name": "General"})).status_code == 200
    first_hidden, follow_up_hidden = (await world.owner.client.get(history)).json()["turns"]
    assert first_hidden["withheld"]
    assert first_hidden["answer"] is None
    assert first_hidden["sources"] == []
    assert follow_up_hidden["question"] == "Anything else?"
    assert follow_up_hidden["query"] == "Anything else?"
    assert follow_up_hidden["sources"] == []
    assert (await world.owner.client.post(f"{path}/restore")).status_code == 204
    assert (await world.owner.client.get(history)).json()["turns"][1]["query"] == query

    assert (await world.owner.client.post(path, json={"name": "General"})).status_code == 200
    await db.execute(
        update(Project)
        .where(Project.id == project_id)
        .values(trashed_at=datetime.now(UTC) - timedelta(days=31))
    )
    assert await trash.purge(db, "project", project_id)
    await db.commit()
    stored = await db.get_one(AskTurn, uuid.UUID(follow_up["id"]))
    assert stored.query == "Anything else?"
    assert (await world.owner.client.get(history)).json()["turns"][1]["query"] == "Anything else?"


async def test_a_conversation_keeps_its_scope(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    first = await ask(world.owner.client, "Where does the falcon nest?", project_id=world.general)

    response = await world.owner.client.post(
        "/ask",
        json={
            "question": "And in the other workspace?",
            "conversation_id": first["conversation_id"],
            "workspace_id": world.other,
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "ask.scope_mismatch"


async def test_any_readable_workspace_or_project_is_a_scope_and_nothing_wider(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    # Acme's editor is also a viewer of Other: both are scopes, from either workspace.
    elsewhere = await ask(world.editor.client, "Anything there?", workspace_id=world.other)
    assert elsewhere["outcome"] == "not_covered"
    turn = await ask(world.editor.client, "Where does the falcon nest?", project_id=world.general)
    assert {source["item_id"] for source in turn["sources"]} >= {str(falcon["nest"])}

    # A workspace or project the person cannot read is never a scope.
    for actor, scope in (
        (world.outsider, {"workspace_id": world.acme}),
        (world.outsider, {"project_id": world.general}),
        (world.viewer, {"project_id": world.secret}),
    ):
        response = await actor.client.post("/ask", json={"question": "Falcon?", **scope})
        assert response.status_code == 404, scope


async def test_without_a_chat_model_the_best_passages_are_returned(
    monkeypatch: pytest.MonkeyPatch, db: AsyncSession, world: World
) -> None:
    fake = install_models(monkeypatch, chat=False)
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()

    turn = await ask(world.owner.client, "Where does the falcon nest?")

    assert turn["outcome"] == "no_model"
    assert turn["conversation_title"] == "Where does the falcon nest?"
    assert turn["answer"] is None
    assert [source["excerpt"] for source in turn["sources"]] == [NEST]
    assert fake.requests == []


async def test_sources_only_never_calls_a_model(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    turn = await ask(world.owner.client, "falcon", mode="sources_only")

    assert turn["outcome"] == "sources_only"
    assert {source["title"] for source in turn["sources"]} == {"Falcon nesting", "Falcon diet"}
    assert fake.requests == []
    assert fake.title_requests == []


async def set_ceiling(world: World, rank: int | None) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": rank}
    )
    assert response.status_code == 200, response.text


async def test_content_above_the_ceiling_never_reaches_the_provider(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await set_ceiling(world, 10)
    await note(db, world.owner, world.general, "Falcon public", "The falcon is grey.", level_rank=0)
    await note(
        db,
        world.owner,
        world.general,
        "Falcon restricted",
        "The falcon carries the vault code 4471.",
        level_rank=20,
    )
    await run_jobs()

    turn = await ask(world.owner.client, "falcon", workspace_id=world.acme)

    assert turn["outcome"] == "answered"
    assert turn["ceiling_limited"] is True
    assert "restricted" not in str(turn).lower()
    assert not fake.sent("4471")
    assert not fake.sent("Falcon restricted")
    # Sources only: nothing is sent, so readable content above the ceiling may be shown.
    listed = await ask(world.owner.client, "falcon", workspace_id=world.acme, mode="sources_only")
    assert "Falcon restricted" in {source["title"] for source in listed["sources"]}
    assert not fake.sent("4471")


async def test_only_content_above_the_ceiling_is_not_covered_with_the_flag(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await set_ceiling(world, 0)
    await note(db, world.owner, world.general, "Vault", "The vault code is 4471.", level_rank=20)
    await run_jobs()

    turn = await ask(world.owner.client, "vault code", workspace_id=world.acme)

    assert (turn["outcome"], turn["ceiling_limited"]) == ("not_covered", True)
    assert fake.requests == []


async def test_follow_up_history_follows_the_ceiling(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=10)
    await run_jobs()
    fake.reply = "It nests on the north tower [1]."
    first = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    assert first["outcome"] == "answered"
    # The answer was written from level 10, which may no longer leave the instance.
    await set_ceiling(world, 0)
    fake.rewrite = "Where exactly does the falcon nest?"

    second = await ask(
        world.owner.client, "Where exactly?", conversation_id=first["conversation_id"]
    )

    [rewrite] = fake.prompts(FAST_MODEL)
    assert "Where does the falcon nest?" in rewrite
    assert "north tower" not in rewrite
    assert (second["outcome"], second["ceiling_limited"]) == ("not_covered", True)
    assert len(fake.calls()) == 1


async def test_the_rate_limit_applies_per_person(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    monkeypatch.setattr(ask_router.AskThrottle, "max_questions", 2)
    for _ in range(2):
        await ask(world.owner.client, "falcon", mode="sources_only")

    refused = await world.owner.client.post("/ask", json={"question": "falcon"})
    assert refused.status_code == 429
    assert refused.json()["code"] == "ask.rate_limited"
    assert refused.json()["params"]["retry_after"] > 0
    await ask(world.viewer.client, "falcon", mode="sources_only")


async def test_answers_are_signalled_with_ids_only(
    world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    received: list[events.Event] = []

    async def handler(session, event: events.Event) -> None:
        received.append(event)

    events.subscribe(handler, actions=["ask.answer", "ask.unanswered"])
    try:
        turn = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
        await ask(
            world.owner.client, "Refund policy for enterprise customers?", workspace_id=world.acme
        )
    finally:
        events.unsubscribe(handler)

    assert [event.action for event in received] == ["ask.answer", "ask.unanswered", "ask.answer"]
    assert received[0].target_id == turn["id"]
    for event in received:
        assert "falcon" not in str(event).lower()
        assert "refund" not in str(event).lower()
    audit = await world.owner.client.get(f"/workspaces/{world.acme}/audit", params={"limit": 200})
    assert not [item for item in audit.json()["items"] if item["action"].startswith("ask.")]


async def test_project_starters_follow_the_askers_language_and_project_access(world: World) -> None:
    response = await world.viewer.client.patch("/auth/me", json={"language": "it"})
    assert response.status_code == 200, response.text
    viewer = await world.viewer.client.get(f"/projects/{world.general}/ask/suggestions")
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["items"][0] == {
        "title": "Cosa è cambiato",
        "question": "Cosa è cambiato di recente?",
    }
    hidden = await world.viewer.client.get(f"/projects/{world.secret}/ask/suggestions")
    assert hidden.status_code == 404


async def test_the_instance_offers_ask(anonymous) -> None:
    assert "ask" in (await anonymous.get("/instance")).json()["capabilities"]


async def test_an_internal_failure_ends_the_stream_with_an_error_event(
    monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat, falcon: dict[str, uuid.UUID]
) -> None:
    async def broken(*args, **kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(ask_router.conversations, "record", broken)

    events_ = await ask_stream(world.owner.client, "Where does the falcon nest?")

    assert [name for name, _ in events_][-1] == "error"
    assert events_[-1][1]["code"] == "ask.failed"
    assert (await world.owner.client.get("/ask/conversations")).json()["total"] == 0


async def test_the_gateway_sees_the_highest_level_among_the_passages_sent(
    db: AsyncSession, world: World, fake: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[LlmCall] = []

    class Recorder:
        async def before(self, call: LlmCall) -> None:
            calls.append(call)

        async def after(self, call: LlmCall, usage) -> None:
            return None

    chain = middleware.chain
    monkeypatch.setattr(middleware, "chain", lambda: [*chain(), Recorder()])
    await set_ceiling(world, 10)
    levels = {"Falcon public": 0, "Falcon internal": 10, "Falcon restricted": 20}
    for title, level in levels.items():
        body = f"A falcon was seen near the {title.split()[1]} tower."
        await note(db, world.owner, world.general, title, body, level_rank=level)
    await run_jobs()

    turn = await ask(world.owner.client, "falcon", workspace_id=world.acme)
    [prompt] = fake.prompts()
    sent = {title for _, title, _ in FakeChat.sources_of(prompt)}
    [answer_call] = [call for call in calls if call.feature == service.ANSWER_FEATURE]

    # Only what was retrieved within the ceiling reached the provider ...
    assert sent == {"Falcon public", "Falcon internal"}
    assert "restricted tower" not in prompt
    assert turn["ceiling_limited"] is True
    # ... and the gateway was told the highest level among it, which its check accepts.
    assert answer_call.max_level_rank == max(levels[title] for title in sent) == 10
    assert answer_call.ceiling_rank == 10

    # With only public passages, the level passed is theirs, not the asker's clearance.
    calls.clear()
    await ask(world.owner.client, "public tower", workspace_id=world.acme)
    [prompt] = fake.prompts()[1:]
    assert {title for _, title, _ in FakeChat.sources_of(prompt)} == {"Falcon public"}
    [answer_call] = [call for call in calls if call.feature == service.ANSWER_FEATURE]
    assert answer_call.max_level_rank == 0


@pytest.mark.parametrize("change", ["raise", "ceiling"])
async def test_access_lost_while_the_query_is_embedded_never_reaches_the_answer(
    db: AsyncSession,
    world: World,
    fake: FakeChat,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Only passages still readable after the embedding call are sent, at their level."""
    calls: list[LlmCall] = []

    class Recorder:
        async def before(self, call: LlmCall) -> None:
            calls.append(call)

        async def after(self, call: LlmCall, usage) -> None:
            return None

    chain = middleware.chain
    monkeypatch.setattr(middleware, "chain", lambda: [*chain(), Recorder()])
    public = await note(db, world.owner, world.general, "Falcon public", NEST, level_rank=0)
    internal = await note(db, world.owner, world.general, "Falcon internal", DIET, level_rank=10)
    await run_jobs()

    fake.embeddings.hold()
    running = asyncio.create_task(ask(world.editor.client, "falcon", workspace_id=world.acme))
    await fake.embeddings.held.wait()
    if change == "raise":
        await memory.raise_level(db, world.owner.principal, internal.id, 20)
        await db.commit()
    else:
        await set_ceiling(world, 0)
    fake.embeddings.release()
    turn = await running

    [prompt] = fake.prompts()
    assert {title for _, title, _ in FakeChat.sources_of(prompt)} == {"Falcon public"}
    assert DIET not in prompt
    assert {source["item_id"] for source in turn["sources"]} == {str(public.id)}
    assert turn["ceiling_limited"] is (change == "ceiling")
    [answer_call] = [call for call in calls if call.feature == service.ANSWER_FEATURE]
    assert answer_call.max_level_rank == 0
