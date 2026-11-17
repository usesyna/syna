"""A workspace that requires two-step verification, seen from Ask Syna and the MCP server."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp.server import rate_limit

from .ask_support import FakeChat, install_models
from .conftest import Api, World
from .mcp_support import call, connect, ok
from .search_support import note, run_jobs
from .test_two_step import enrol
from .test_two_step_domains import require_two_step

NEST = "The falcon nests on the north tower of the castle."
HELD = (403, "workspace.two_step_required")


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


def held(response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


async def test_asking_and_saved_answers_are_held_without_two_step(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()
    editor = world.editor.client
    asked = await editor.post("/ask", json={"question": "falcon", "workspace_id": world.acme})
    assert asked.json()["outcome"] == "answered"
    conversation_id, turn_id = asked.json()["conversation_id"], asked.json()["id"]
    unscoped = await editor.post("/ask", json={"question": "falcon"})
    assert unscoped.json()["outcome"] == "answered"
    calls = len(fake.calls())

    await require_two_step(world)
    token, _ = await api.token(world.editor)

    for client in (editor, token):
        refused = await client.post("/ask", json={"question": "falcon", "workspace_id": world.acme})
        assert held(refused) == HELD
        follow_up = await client.post(
            "/ask", json={"question": "and then?", "conversation_id": conversation_id}
        )
        assert held(follow_up) == HELD
        everywhere = await client.post("/ask", json={"question": "falcon"})
        assert everywhere.json()["outcome"] == "not_covered"
        # The conversation asked in the workspace is left out, and held when opened.
        listed = (await client.get("/ask/conversations")).json()["items"]
        assert conversation_id not in [item["id"] for item in listed]
        url = f"/ask/conversations/{conversation_id}"
        assert held(await client.get(url)) == HELD
        assert held(await client.put(f"{url}/turns/{turn_id}/feedback", json={"vote": "up"})) == (
            HELD
        )
        assert held(await client.get(f"/workspaces/{world.acme}/ask/unanswered")) == HELD
        assert held(await client.get(f"/projects/{world.general}/ask/suggestions")) == HELD
    # A conversation asked of every workspace stays, without what Acme gave it.
    unscoped_shown = await editor.get(f"/ask/conversations/{unscoped.json()['conversation_id']}")
    [turn] = unscoped_shown.json()["turns"]
    assert (turn["answer"], turn["withheld"]) == (None, True)
    assert NEST not in unscoped_shown.text
    assert len(fake.calls()) == calls

    await enrol(world.editor)
    assert (await editor.get(f"/ask/conversations/{conversation_id}")).status_code == 200
    listed = (await editor.get("/ask/conversations")).json()["items"]
    assert conversation_id in [item["id"] for item in listed]


async def test_agent_tokens_without_two_step_are_held_out_of_the_workspace(
    api: Api, db: AsyncSession, world: World, fake: FakeChat
) -> None:
    await note(db, world.owner, world.general, "Falcon nesting", NEST, level_rank=0)
    await run_jobs()
    _, owner_token = await api.token(world.owner)
    async with connect(owner_token["token"]) as client:
        page = await ok(client, "create_page", project_id=world.general, title="Falcon plan")
    page_id = page.data["page"]["id"]
    await require_two_step(world)
    _, created = await api.token(world.editor)

    async with connect(created["token"]) as client:
        workspaces = await ok(client, "list_workspaces")
        assert world.acme not in [w["id"] for w in workspaces.data["workspaces"]]
        assert (await ok(client, "search", query="falcon")).data["hits"] == []
        assert (await ok(client, "ask", question="falcon")).data["outcome"] == "not_covered"
        held_tools = (
            ("list_projects", {"workspace_id": world.acme}),
            ("list_pages", {"project_id": world.general}),
            ("ask", {"question": "falcon", "workspace_id": world.acme}),
            ("ask", {"question": "falcon", "project_id": world.general}),
            ("create_note", {"project_id": world.general, "text": "A falcon"}),
            ("create_page", {"project_id": world.general, "title": "Falcon"}),
        )
        for tool, arguments in held_tools:
            refused = await call(client, tool, **arguments)
            assert refused.error["code"] == "workspace.two_step_required", (tool, refused.text)
        # A page is addressed by id alone: it is out of reach like for the REST API.
        for tool, arguments in (
            ("get_page", {"id": page_id}),
            ("update_page", {"id": page_id, "markdown": "x", "mode": "append"}),
        ):
            refused = await call(client, tool, **arguments)
            assert refused.error["code"] == "page.not_found", (tool, refused.text)
        assert not any(NEST in prompt for prompt in fake.prompts())

    # Once the person turns two-step on, the same token gets back in.
    await enrol(world.editor)
    async with connect(created["token"]) as client:
        hits = (await ok(client, "search", query="falcon")).data["hits"]
        assert "Falcon nesting" in [hit["title"] for hit in hits]
        assert (await ok(client, "get_page", id=page_id)).data["page"]["title"] == "Falcon plan"
