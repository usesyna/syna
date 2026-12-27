"""What a saved turn tells: the query searched, the unanswered log, a stopped answer;
the conversations list; honesty with any-word retrieval."""

import asyncio
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import conversations, service
from syna.ask import router as ask_router
from syna.ask.models import AskTurn
from syna.ask.schemas import AskRequest
from syna.memory import service as memory
from syna.search import service as search

from .ask_support import FAST_MODEL, FakeChat, ask, install_models
from .conftest import World
from .search_support import note, run_jobs

NEST = "The falcon nests on the north tower of the castle."
DIET = "The falcon eats mice and small birds caught in the fields."


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.fixture
async def falcon(db: AsyncSession, world: World, fake: FakeChat) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await note(db, world.owner, world.general, "Falcon diet", DIET, level_rank=0)
    await run_jobs()


def _sources(prompt: str) -> list[str]:
    return [text for _, _, text in FakeChat.sources_of(prompt)]


async def test_only_weak_passages_end_as_not_covered_and_logged(
    world: World, fake: FakeChat, falcon: None
) -> None:
    # The model answers only when a source mentions what is asked.
    def reply(prompt: str) -> str:
        return (
            "Refunds take a week [1]."
            if "refund" in " ".join(_sources(prompt))
            else ("[NOT_COVERED]")
        )

    fake.reply = reply

    turn = await ask(
        world.owner.client,
        "What is the refund policy of the falcon project?",
        project_id=world.general,
    )

    # "falcon" matched: passages were sent, within the budget, and did not cover it.
    [prompt] = fake.prompts()
    assert 1 <= len(_sources(prompt)) <= service.PASSAGES
    assert (turn["outcome"], turn["answer"], turn["sources"]) == (
        "not_covered",
        service.NOT_COVERED_TEXT,
        [],
    )
    assert turn["logged_unanswered"] is True
    assert turn["query"] == "What is the refund policy of the falcon project?"


async def test_the_turn_tells_whether_the_question_was_logged(
    world: World, fake: FakeChat, falcon: None
) -> None:
    answered = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    everywhere = await ask(world.owner.client, "Refund policy for enterprise customers?")
    opted = await world.owner.client.put("/ask/preferences", json={"log_questions": False})
    assert opted.status_code == 200
    opted_out = await ask(
        world.owner.client, "Refund policy for enterprise customers?", workspace_id=world.acme
    )

    assert (answered["outcome"], answered["logged_unanswered"]) == ("answered", False)
    # Asked of every workspace: never logged.
    assert (everywhere["outcome"], everywhere["logged_unanswered"]) == ("not_covered", False)
    assert (opted_out["outcome"], opted_out["logged_unanswered"]) == ("not_covered", False)
    detail = await world.owner.client.get(f"/ask/conversations/{answered['conversation_id']}")
    [turn] = detail.json()["turns"]
    assert (turn["logged_unanswered"], turn["query"]) == (False, "Where does the falcon nest?")


async def test_a_follow_up_keeps_the_query_it_searched(
    world: World, fake: FakeChat, falcon: None
) -> None:
    first = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    fake.rewrite = "What does the falcon eat?"

    second = await ask(
        world.owner.client, "And what does it eat?", conversation_id=first["conversation_id"]
    )

    assert second["query"] == "What does the falcon eat?"
    detail = (await world.owner.client.get(f"/ask/conversations/{first['conversation_id']}")).json()
    assert [(turn["question"], turn["query"]) for turn in detail["turns"]] == [
        ("Where does the falcon nest?", "Where does the falcon nest?"),
        ("And what does it eat?", "What does the falcon eat?"),
    ]


async def test_conversations_are_listed_by_workspace_and_title(
    world: World, fake: FakeChat, falcon: None
) -> None:
    await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    await ask(world.owner.client, "Qual è la città del falco?", workspace_id=world.acme)
    await ask(world.owner.client, "What does the falcon eat?", workspace_id=world.other)
    await ask(world.owner.client, "Falcon 100% done?")

    async def titles(**params) -> tuple[list[str], int]:
        response = await world.owner.client.get("/ask/conversations", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        return [item["title"] for item in page["items"]], page["total"]

    assert await titles(workspace_id=world.acme) == (
        ["Qual è la città del falco?", "Where does the falcon nest?"],
        2,
    )
    assert await titles(q="CITTA") == (["Qual è la città del falco?"], 1)
    assert await titles(q="falcon", workspace_id=world.other) == (
        ["What does the falcon eat?"],
        1,
    )
    # Wildcards are text.
    assert await titles(q="100%") == (["Falcon 100% done?"], 1)
    assert await titles(q="_") == ([], 0)
    first, total = await titles(q="falcon", limit=1)
    second, _ = await titles(q="falcon", limit=1, offset=1)
    assert (len(first), len(second), total) == (1, 1, 3)
    assert first != second
    # Somebody else's workspace: nothing, as if it were empty.
    assert await titles(workspace_id=str(uuid.uuid4())) == ([], 0)
    outsider = await world.outsider.client.get(
        "/ask/conversations", params={"workspace_id": world.acme}
    )
    assert outsider.json() == {"items": [], "total": 0}


async def test_only_the_first_question_is_used_to_generate_the_title(
    world: World, fake: FakeChat, falcon: None
) -> None:
    fake.title = ' "Falcon nesting" '
    question = "Where can I read about Falcon nesting?"
    first = await ask(world.owner.client, question, workspace_id=world.acme)
    assert first["conversation_title"] == "Falcon nesting"
    assert first["model_workspace_id"] == world.acme
    assert first["model_level_rank"] == 0
    [request] = fake.title_requests
    assert request["messages"][1:] == [{"role": "user", "content": question}]

    path = f"/ask/conversations/{first['conversation_id']}"
    renamed = await world.owner.client.patch(path, json={"title": "My title"})
    assert renamed.status_code == 200, renamed.text
    follow_up = await ask(
        world.owner.client, "What do they eat?", conversation_id=first["conversation_id"]
    )
    assert follow_up["conversation_title"] == "My title"
    assert (await world.owner.client.get(path)).json()["title"] == "My title"
    assert len(fake.title_requests) == 1


@pytest.mark.parametrize("completion", ["William Shakespeare", "wrote Ham", "wrote " * 100])
async def test_a_generated_title_must_be_an_excerpt_of_the_question(
    world: World, fake: FakeChat, falcon: None, completion: str
) -> None:
    fake.title = completion
    question = "Who wrote Hamlet? Is it mentioned in Falcon nesting?"
    turn = await ask(world.owner.client, question, workspace_id=world.acme)

    assert turn["conversation_title"] == question
    assert len(fake.title_requests) == 1


async def test_an_all_workspace_question_without_a_model_route_is_titled_locally(
    world: World, fake: FakeChat
) -> None:
    override = await world.admin.client.put(
        f"/workspaces/{world.acme}/models/chat",
        json={"provider": "anthropic", "model": "workspace-chat", "api_key": "sk-workspace"},
    )
    assert override.status_code == 200, override.text
    question = "Who wrote Hamlet?"
    fake.title = "Hamlet"

    turn = await ask(world.owner.client, question)

    assert turn["outcome"] == "not_covered"
    assert turn["conversation_title"] == question
    assert fake.requests == fake.title_requests == []


async def test_only_one_session_claims_the_intro_without_changing_preferences(world: World) -> None:
    path = "/ask/intro"
    await world.owner.client.put("/ask/preferences", json={"log_questions": False})
    first, second = await asyncio.gather(
        world.owner.client.post(path), world.owner.client.post(path)
    )
    assert first.status_code == second.status_code == 200
    assert sorted(response.json()["show_intro"] for response in (first, second)) == [False, True]
    assert (await world.viewer.client.post(path)).json() == {"show_intro": True}
    assert (await world.owner.client.get("/ask/preferences")).json() == {"log_questions": False}
    await world.owner.client.put("/ask/preferences", json={"log_questions": True})
    assert (await world.owner.client.post(path)).json() == {"show_intro": False}


async def test_a_generic_starter_uses_the_selected_project(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    question = "What changed recently?"
    matching = await note(
        db, world.owner, world.general, "Operations changelog", question, level_rank=0
    )
    outside = await note(db, world.owner, world.secret, "Design changelog", question, level_rank=0)
    await run_jobs()
    fake.embeddings.inputs.clear()

    turn = await ask(world.owner.client, question, project_id=world.general)

    assert turn["outcome"] == "answered"
    assert turn["question"] == turn["query"] == turn["conversation_title"] == question
    assert [source["item_id"] for source in turn["sources"]] == [str(matching.id)]
    [request] = fake.title_requests
    assert request["messages"][-1]["content"] == question
    assert not fake.sent(outside.title)


@pytest.mark.parametrize("how", ["closed", "cancelled"])
async def test_a_stopped_answer_is_saved_with_the_text_so_far(
    db: AsyncSession, world: World, fake: FakeChat, falcon: None, how: str
) -> None:
    fake.piece = 40
    fake.reply = "It nests on the north tower [1]. It eats mice and small birds [2]."
    payload = AskRequest(question="Tell me about the falcon", workspace_id=uuid.UUID(world.acme))

    response = await ask_router.ask_question_stream(payload, world.owner.principal, db)
    body = response.body_iterator
    start = await anext(body)
    token = await anext(body)
    if how == "closed":
        await body.aclose()
    else:
        with pytest.raises(asyncio.CancelledError):
            await body.athrow(asyncio.CancelledError())

    assert start.startswith(b"event: start")
    assert token.startswith(b"event: token")
    [conversation] = (await world.owner.client.get("/ask/conversations")).json()["items"]
    detail = await world.owner.client.get(f"/ask/conversations/{conversation['id']}")
    [turn] = detail.json()["turns"]
    assert turn["stopped"] is True
    assert turn["outcome"] == "answered"
    assert turn["answer"] == "It nests on the north tower [1]. It"
    assert [source["number"] for source in turn["sources"]] == [1]
    assert turn["query"] == "Tell me about the falcon"
    assert turn["logged_unanswered"] is False


async def test_a_complete_stream_is_not_stopped(world: World, fake: FakeChat, falcon: None) -> None:
    turn = await ask(world.owner.client, "Where does the falcon nest?")
    assert turn["stopped"] is False


@pytest.mark.parametrize("outcome", ["answered", "not_covered", "legacy_not_covered"])
async def test_saved_rewrites_follow_the_access_of_an_uncited_dependency(
    db: AsyncSession, world: World, fake: FakeChat, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    dependency = await note(
        db,
        world.owner,
        world.general,
        "Launch plan for Project Nightingale",
        "The launch plan is confidential.",
        level_rank=10,
    )
    reference = await note(
        db, world.owner, world.general, "Launch date", "The launch is on Friday.", level_rank=0
    )
    await run_jobs()
    original = search.retrieve

    async def follow_up_retrieval(session, principal, query, **kwargs):
        if outcome != "answered":
            return []
        passages = await original(session, principal, "launch date", **kwargs)
        return [passage for passage in passages if passage.item_id == reference.id]

    def reply(prompt: str) -> str:
        [citation] = [
            number for number, title, _ in FakeChat.sources_of(prompt) if title == reference.title
        ]
        return f"Project Nightingale launches on Friday [{citation}]."

    fake.reply = reply
    first = await ask(world.editor.client, "launch", project_id=world.general)
    assert [source["item_id"] for source in first["sources"]] == [str(reference.id)]
    saved = await db.get_one(AskTurn, uuid.UUID(first["id"]))
    assert dependency.id in saved.item_ids

    monkeypatch.setattr(search, "retrieve", follow_up_retrieval)
    fake.reply = "It is on Friday [1]."
    fake.rewrite = "When is the Project Nightingale launch?"
    question = "When is it?"
    second = await ask(world.editor.client, question, conversation_id=first["conversation_id"])
    assert second["outcome"] == ("answered" if outcome == "answered" else "not_covered")
    [rewrite_prompt] = fake.prompts(FAST_MODEL)
    assert "Project Nightingale launches on Friday" in rewrite_prompt
    assert second["query"] == fake.rewrite
    assert all(source["item_id"] != str(dependency.id) for source in second["sources"])

    if outcome == "legacy_not_covered":
        old = await db.get_one(AskTurn, uuid.UUID(second["id"]))
        old.item_ids = []
        old.provenance = None
        await db.commit()
    else:
        await memory.raise_level(db, world.owner.principal, dependency.id, 20)
        await db.commit()

    detail = await world.editor.client.get(f"/ask/conversations/{first['conversation_id']}")
    assert detail.status_code == 200, detail.text
    turn = detail.json()["turns"][-1]
    assert (turn["question"], turn["query"]) == (question, question)
    if outcome == "answered":
        assert (turn["withheld"], turn["answer"]) == (True, None)


@pytest.mark.parametrize("no_results", [False, True])
async def test_saved_rewrite_follows_private_source_on_reload(world, fake, monkeypatch, no_results):
    from syna.search import service as search

    from .test_page_memory import settle
    from .test_pages import create
    from .test_private_pages import change

    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200
    source = await create(world.editor, world.general, "Falcon nesting", level_rank=0)
    await settle(source["id"], [NEST])
    await run_jobs()
    first = await ask(world.owner.client, "Where does the falcon nest?", workspace_id=world.acme)
    assert first["outcome"] == "answered"
    fake.rewrite = "What is the falcon doing on the north tower?"
    if no_results:

        async def empty(*args, **kwargs):
            return []

        monkeypatch.setattr(search, "retrieve", empty)
    question = "What is it doing there?"
    second = await ask(world.owner.client, question, conversation_id=first["conversation_id"])
    assert second["query"] == fake.rewrite
    if no_results:
        assert second["outcome"] == "not_covered"
    await change(world.editor, source, "author")
    result = await world.owner.client.get(f"/ask/conversations/{first['conversation_id']}")
    assert result.json()["turns"][-1]["query"] == question
    assert not result.json()["turns"][0]["sources"]


async def test_a_verified_answer_is_found_behind_newer_ones_and_follows_access(
    db: AsyncSession,
    world: World,
    fake: FakeChat,
    falcon: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conversations, "VERIFIED_AT_ONCE", 1)

    async def found(client, workspace_id: str) -> bool:
        response = await client.get("/ask/verified-answer", params={"workspace_id": workspace_id})
        assert response.status_code == 200, response.text
        return response.json()["found"]

    assert not await found(world.editor.client, world.acme)
    first = await ask(world.editor.client, "Where does the falcon nest?", workspace_id=world.acme)
    assert first["sources"]
    assert await found(world.editor.client, world.acme)
    # It is the caller's own answer, of that workspace.
    assert not await found(world.owner.client, world.acme)
    assert not await found(world.outsider.client, world.acme)

    # Newer ones that do not count: stopped, without sources, not answered.
    for change in ({"stopped": True}, {"sources": []}, {"outcome": "not_covered"}):
        other = await ask(world.editor.client, "What does the falcon eat?", workspace_id=world.acme)
        turn = await db.get_one(AskTurn, uuid.UUID(other["id"]))
        for name, value in change.items():
            setattr(turn, name, value)
        await db.commit()
    assert await found(world.editor.client, world.acme)

    # Nor does it, once something it relied on is out of reach.
    for item_id in (await db.get_one(AskTurn, uuid.UUID(first["id"]))).item_ids:
        await memory.raise_level(db, world.owner.principal, item_id, 20)
    await db.commit()
    assert not await found(world.editor.client, world.acme)
