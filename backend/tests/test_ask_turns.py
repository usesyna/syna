"""What a saved turn tells: the query searched, the unanswered log, a stopped answer;
the conversations list; suggested questions; honesty with any-word retrieval."""

import asyncio
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import router as ask_router
from syna.ask import service
from syna.ask.schemas import AskRequest

from .ask_support import FakeChat, ask, install_models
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


async def test_starter_topic_only_uses_readable_pages_in_scope(
    world: World, fake: FakeChat
) -> None:
    pages = {}
    for title, rank in (("Release checklist", 0), ("Restricted planning", 20)):
        page = await world.owner.client.post(
            f"/projects/{world.general}/pages", json={"title": title, "level_rank": rank}
        )
        assert page.status_code == 201, page.text
        pages[title] = page.json()["id"]
    path = "/ask/starter-topic"
    viewer = await world.viewer.client.get(path, params={"project_id": world.general})
    expected = {"title": "Release checklist", "page_id": pages["Release checklist"]}
    assert viewer.json() == expected
    assert (await world.viewer.client.get(path)).json() == expected
    assert (
        await world.viewer.client.get(path, params={"project_id": world.secret})
    ).status_code == 404
    assert (await world.owner.client.get(path, params={"workspace_id": world.other})).json() is None

    # The newer page can be read by the owner but cannot be sent to the model.
    ceiling = await world.admin.client.patch(
        f"/workspaces/{world.acme}/settings", json={"external_processing_max_rank": 0}
    )
    assert ceiling.status_code == 200, ceiling.text
    assert (await world.owner.client.get(path, params={"workspace_id": world.acme})).json() is None


async def test_a_starter_uses_page_passages_without_copying_the_title_into_the_question(
    world: World, fake: FakeChat
) -> None:
    title = "Operations checklist"
    page = await world.owner.client.post(
        f"/projects/{world.general}/pages", json={"title": title, "level_rank": 10}
    )
    assert page.status_code == 201, page.text
    page_id = page.json()["id"]
    await run_jobs()
    fake.reply = "Check the operations checklist [1]."
    question = "What changed recently?"

    turn = await ask(world.owner.client, question, starter_page_id=page_id)

    assert turn["outcome"] == "answered"
    assert turn["model_workspace_id"] == world.acme
    assert turn["model_level_rank"] == 10
    assert turn["question"] == turn["query"] == turn["conversation_title"] == question
    assert [source["page_id"] for source in turn["sources"]] == [page_id]
    [request] = fake.title_requests
    assert request["messages"][-1]["content"] == question
    assert [title] == [title for _, title, _ in FakeChat.sources_of(fake.prompts()[0])]

    # A submitted ID does not bypass the current reader's clearance.
    fake.requests.clear()
    fake.title_requests.clear()
    fake.embeddings.inputs.clear()
    hidden = await ask(world.viewer.client, question, starter_page_id=page_id)
    assert hidden["question"] == question
    assert not fake.sent(title)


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


async def test_suggested_questions_find_their_page(world: World, fake: FakeChat) -> None:
    titles = [
        "Piano di lancio Q3",
        "Onboarding checklist for new hires",
        "Come richiedere le ferie",
    ]
    for title in titles:
        response = await world.owner.client.post(
            f"/projects/{world.general}/pages", json={"title": title, "level_rank": 0}
        )
        assert response.status_code == 201, response.text
    await run_jobs()

    suggestions = await world.viewer.client.get(f"/projects/{world.general}/ask/suggestions")

    items = suggestions.json()["items"]
    assert {item["title"] for item in items} == set(titles)
    for item in items:
        assert item["title"] in item["question"]
        turn = await ask(
            world.viewer.client, item["question"], project_id=world.general, mode="sources_only"
        )
        assert turn["outcome"] == "sources_only"
        assert turn["sources"][0]["item_id"] == item["item_id"], item["question"]
