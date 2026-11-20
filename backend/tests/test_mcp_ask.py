"""The ask tool of the MCP server: grounded answers within the token's reach, nothing kept."""

import inspect
import uuid

import httpx2
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask.models import AskConversation, AskTurn, AskUnanswered
from syna.audit.models import AuditEvent
from syna.auth import service as auth_service
from syna.db import SessionLocal
from syna.llm import providers
from syna.mcp import content
from syna.mcp.server import rate_limit
from syna.memory import service as memory

from .ask_support import FakeChat, install_models
from .conftest import Api, World
from .mcp_support import call, connect, ok
from .search_support import imported, note, run_jobs

NEST = "The falcon nests on the north tower of the castle."


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


async def token(api: Api, actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


async def kept(db: AsyncSession) -> tuple[int, int, int]:
    """Conversations, turns and unanswered questions stored."""
    counts = []
    for model in (AskConversation, AskTurn, AskUnanswered):
        counts.append(await db.scalar(select(func.count()).select_from(model)))
    return tuple(counts)


async def test_ask_answers_with_numbered_sources_and_keeps_nothing(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    item = await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()

    async with connect(await token(api, world.editor, read_only=True)) as client:
        assert "ask" in {tool.name for tool in (await client.list_tools()).tools}
        result = await ok(
            client, "ask", question="Where does the falcon nest?", workspace_id=world.acme
        )

    assert result.data["outcome"] == "answered"
    assert result.data["saved"] is False
    assert "[1]" in result.data["answer"]
    [source] = result.data["sources"]
    assert source["number"] == 1
    assert source["id"] == str(item.id)
    assert (source["title"], source["kind"]) == ("Falcon nesting", "source")
    assert source["link"] == content.memory_link(item.id)
    assert source["untrusted"] is True
    assert "Answer:" in result.text
    assert f"[1] Falcon nesting (note) {content.memory_link(item.id)}" in result.text
    assert result.text.startswith(content.UNTRUSTED_PREFACE)
    # Nothing of the question is kept: no conversation, no turn, no audit entry.
    assert await kept(db) == (0, 0, 0)
    assert not list(await db.scalars(select(AuditEvent).where(AuditEvent.action.like("ask.%"))))


async def test_a_question_not_covered_is_not_logged(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    async with connect(await token(api, world.owner)) as client:
        result = await ok(
            client, "ask", question="What is the vault code?", project_id=world.general
        )

    assert (result.data["outcome"], result.data["answer"], result.data["sources"]) == (
        "not_covered",
        None,
        [],
    )
    assert "does not cover" in result.text
    assert fake.requests == []
    assert await kept(db) == (0, 0, 0)


async def test_ask_stays_within_the_reach_of_the_token(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    owner = world.owner
    await note(
        db, owner, world.general, "Falcon public", "A falcon near the public tower.", level_rank=0
    )
    await note(
        db,
        owner,
        world.general,
        "Falcon internal",
        "A falcon near the internal tower.",
        level_rank=10,
    )
    await note(
        db, owner, world.secret, "Falcon secret", "A falcon near the secret tower.", level_rank=0
    )
    await note(
        db,
        owner,
        world.other_general,
        "Falcon other",
        "A falcon near the other tower.",
        level_rank=0,
    )
    await run_jobs()
    capped = await token(api, owner, read_only=True, project_ids=[world.general], max_level_rank=0)

    async with connect(capped) as client:
        result = await ok(client, "ask", question="falcon")
        elsewhere = await call(client, "ask", question="falcon", project_id=world.secret)

    assert result.data["outcome"] == "answered"
    assert [source["title"] for source in result.data["sources"]] == ["Falcon public"]
    for code in ("internal", "secret", "other"):
        assert not any(f"{code} tower" in prompt for prompt in fake.prompts())
        assert f"{code} tower" not in result.dump()
    assert elsewhere.error["code"] == "project.not_found"
    assert len(fake.calls()) == 1


async def test_an_answer_built_on_imported_content_is_labelled_untrusted(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await imported(db, world.general, "Falcon issue", "The falcon issue was fixed in the release.")
    await run_jobs()

    async with connect(await token(api, world.editor)) as client:
        result = await ok(client, "ask", question="falcon issue", workspace_id=world.acme)

    assert result.data["outcome"] == "answered"
    assert result.data["untrusted_content"] is True
    assert result.data["sources"][0]["untrusted"] is True
    assert result.text.startswith(content.UNTRUSTED_PREFACE)


async def test_without_a_chat_model_ask_returns_the_passages(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_models(monkeypatch, chat=False)
    item = await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()

    async with connect(await token(api, world.editor)) as client:
        result = await ok(client, "ask", question="falcon nest", workspace_id=world.acme)

    assert (result.data["outcome"], result.data["answer"]) == ("no_model", None)
    assert [source["id"] for source in result.data["sources"]] == [str(item.id)]
    assert NEST in result.text


async def test_asking_from_an_agent_counts_against_the_personal_rate_limit(
    api: Api, world: World, fake: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.ask import router as ask_router

    monkeypatch.setattr(ask_router.throttle, "attempt", lambda user_id: 7)
    async with connect(await token(api, world.editor)) as client:
        refused = await call(client, "ask", question="falcon")

    assert refused.error == {
        "code": "ask.rate_limited",
        "message": "Too many questions in a short time: try again in 7 seconds",
        "params": {"retry_after": 7},
    }
    assert fake.requests == []


async def test_scopes_that_do_not_match_are_refused(api: Api, world: World, fake: FakeChat) -> None:
    async with connect(await token(api, world.owner)) as client:
        mismatch = await call(
            client, "ask", question="falcon", workspace_id=world.other, project_id=world.general
        )
        unknown = await call(client, "ask", question="falcon", workspace_id=str(uuid.uuid4()))

    assert mismatch.error["code"] == "request.invalid"
    assert unknown.error["code"] == "workspace.not_found"


# --- Access that changes while the model answers ----------------------------------------


def while_answering(monkeypatch: pytest.MonkeyPatch, fake: FakeChat, change) -> None:
    """The provider commits ``change`` when it receives the answer request, then answers."""
    pending = [change]

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if pending and not request.url.path.endswith("/embeddings"):
            async with SessionLocal() as session:
                await pending.pop()(session)
                await session.commit()
        response = fake.handle(request)
        return await response if inspect.isawaitable(response) else response

    monkeypatch.setattr(providers, "transport", httpx2.MockTransport(handle))


async def test_an_answer_whose_source_was_raised_meanwhile_is_withheld(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat
) -> None:
    public = await note(db, world.owner, world.general, "Falcon colour", "The falcon is grey.")
    nest = await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=10)
    await run_jobs()

    async def raise_level(session: AsyncSession) -> None:
        await memory.raise_level(session, world.owner.principal, nest.id, 20)

    while_answering(monkeypatch, fake, raise_level)

    async with connect(await token(api, world.owner, max_level_rank=10)) as client:
        result = await ok(client, "ask", question="falcon nesting colour", workspace_id=world.acme)

    assert "north tower" in fake.prompts()[0]
    assert result.data["outcome"] == "withheld"
    assert result.data["answer"] is None
    assert "north tower" not in result.dump()
    assert "Falcon nesting" not in result.dump()
    assert [source["id"] for source in result.data["sources"]] == [str(public.id)]


async def test_a_token_revoked_while_the_model_answers_gets_nothing(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, fake: FakeChat
) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()
    value, created = await api.token(world.owner)
    secret = value.headers["Authorization"].removeprefix("Bearer ")

    async def revoke(session: AsyncSession) -> None:
        await auth_service.delete_access_token(session, world.owner.id, uuid.UUID(created["id"]))

    while_answering(monkeypatch, fake, revoke)

    async with connect(secret) as client:
        # Listed first: the client reads the tools again for a call it has not seen yet.
        await client.list_tools()
        result = await call(client, "ask", question="falcon nesting", workspace_id=world.acme)

    assert result.error["code"] == "auth.invalid_token"
    assert "north tower" not in result.dump()
    assert "Falcon nesting" not in result.dump()


async def test_ask_tells_the_model_who_the_token_belongs_to(
    api: Api, world: World, fake: FakeChat
) -> None:
    fake.reply = "[ABOUT_YOU] You are Viewer, a viewer of Acme."

    async with connect(await token(api, world.viewer, read_only=True)) as client:
        result = await ok(client, "ask", question="Who am I?", workspace_id=world.acme)

    assert result.data["outcome"] == "answered"
    assert result.data["sources"] == []
    [body] = fake.calls()
    system = body["messages"][0]["content"]
    assert "Name: Viewer" in system
    assert 'Role in the workspace "Acme": viewer' in system
    assert world.viewer.email not in system
