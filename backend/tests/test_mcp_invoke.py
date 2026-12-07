"""One tool call, apart from the MCP transport (``syna.mcp.invoke``).

The MCP server calls it with a token's principal for an agent; the assistant with the
person's browser session. Who the call is for (``Call.actor``) decides how its writes
are recorded: source, page revision, client name and audit action.
"""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.auth.principal import (
    SESSION_COOKIE,
    Principal,
    principal_from_session_token,
    principal_of_token,
)
from syna.db import SessionLocal
from syna.mcp import content, tools
from syna.mcp.invoke import invoke
from syna.memory.models import MemoryItem
from syna.pages.models import Page, PageRevision, PageRevisionAgent

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .search_support import note, run_jobs


async def _token(api: Api, actor: Actor) -> tuple[str, Principal]:
    _, created = await api.token(actor)
    async with SessionLocal() as session:
        principal = await principal_of_token(session, uuid.UUID(created["id"]))
    assert principal is not None
    return created["token"], principal


async def _session_of(actor: Actor) -> Principal:
    async with SessionLocal() as session:
        principal = await principal_from_session_token(
            session, actor.client.cookies[SESSION_COOKIE]
        )
    assert principal is not None
    return principal


def _as_sent(data: dict) -> dict:
    """Structured content as the server sends it: JSON, labelled untrusted."""
    return {**json.loads(json.dumps(data, default=str)), "untrusted_content": True}


async def test_invoke_for_an_agent_answers_as_the_server_does(api: Api, world: World) -> None:
    token, principal = await _token(api, world.editor)
    async with connect(token) as client:
        for name, arguments in [
            ("list_workspaces", {}),
            ("list_projects", {"workspace_id": world.acme}),
            ("get_page", {"id": str(uuid.uuid4())}),
            ("no_such_tool", {}),
            ("list_projects", {"workspace_id": "not an id"}),
        ]:
            served = await call(client, name, **arguments)
            invoked = await invoke(principal, tools.MCP, name, arguments)

            if invoked.error is None:
                assert invoked.outcome is not None
                assert not served.is_error, served.text
                assert served.data == _as_sent(invoked.outcome.data)
                assert served.text == f"{content.UNTRUSTED_PREFACE}\n\n{invoked.outcome.text}"
            else:
                assert invoked.outcome is None
                assert served.error["code"] == invoked.code
                assert served.error["message"] == invoked.error.message
                assert served.error["params"] == json.loads(
                    json.dumps(invoked.error.params, default=str)
                )


async def test_an_unknown_argument_is_answered_with_the_allowed_ones(
    api: Api, world: World
) -> None:
    _, principal = await _token(api, world.editor)
    wrong = await invoke(principal, tools.MCP, "search", {"query": "pump", "text": "pump"})
    assert wrong.error is not None
    assert wrong.error.code == "request.invalid"
    assert wrong.error.message.endswith(
        "allowed: query, workspace_id, project_id, max_level, database_id, kinds, source_types, "
        "connection_id, author, author_user_id, verified, since, until, limit, cursor)"
    )
    none = await invoke(principal, tools.MCP, "list_workspaces", {"surprise": True})
    assert none.error is not None
    assert none.error.message.endswith("allowed: none)")
    # Another kind of mistake does not list them.
    missing = await invoke(principal, tools.MCP, "search", {})
    assert missing.error is not None
    assert "allowed" not in missing.error.message
    # Nor does an unknown field inside an argument: the tool's parameters would not fix it.
    nested = await invoke(
        principal,
        tools.MCP,
        "create_rows",
        {"database_id": str(uuid.uuid4()), "rows": [{"titel": "Pump"}]},
    )
    assert nested.error is not None
    assert "rows.0.titel" in nested.error.message
    assert "allowed" not in nested.error.message


async def test_invoke_returns_the_content_rows_the_call_loaded(api: Api, world: World) -> None:
    token, principal = await _token(api, world.editor)
    async with connect(token) as client:
        page = (
            await ok(client, "create_page", project_id=world.general, title="Plan", markdown="x")
        ).data["page"]

    invoked = await invoke(principal, tools.MCP, "get_page", {"id": page["id"]})

    assert invoked.error is None
    assert (Page, (uuid.UUID(page["id"]),)) in invoked.loaded
    assert invoked.loaded[(Page, (uuid.UUID(page["id"]),))]["level_rank"] == page["level"]["rank"]


async def test_invoke_returns_the_content_rows_shown_without_loading_them(
    api: Api, world: World, db: AsyncSession
) -> None:
    item = await note(db, world.editor, world.general, "Falcon", "The falcon nests up north.")
    await run_jobs()
    _, principal = await _token(api, world.editor)

    invoked = await invoke(principal, tools.MCP, "search", {"query": "falcon nests"})

    assert invoked.error is None
    assert (MemoryItem, (item.id,)) in invoked.shown


async def test_page_revisions_written_through_mcp_name_the_agent(
    api: Api, world: World, db: AsyncSession
) -> None:
    token, _ = await _token(api, world.editor)
    async with connect(token) as client:
        page = (
            await ok(client, "create_page", project_id=world.general, title="Plan", markdown="a")
        ).data["page"]
        await ok(client, "update_page", id=page["id"], markdown="b", mode="append")

    revisions = (
        await db.execute(
            select(PageRevision.agent, PageRevision.label).where(
                PageRevision.page_id == uuid.UUID(page["id"]), PageRevision.label.is_not(None)
            )
        )
    ).all()
    assert len(revisions) == 2
    assert {agent for agent, _ in revisions} == {PageRevisionAgent.MCP}
    assert all(label.startswith("Written by an agent through MCP") for _, label in revisions)


async def test_the_assistants_writes_are_recorded_as_its_own(
    world: World, db: AsyncSession
) -> None:
    principal = await _session_of(world.editor)
    conversation_id, proposal_id = uuid.uuid4(), uuid.uuid4()
    actor = tools.AssistantActor(conversation_id, proposal_id)

    created = await invoke(
        principal,
        actor,
        "create_page",
        {"project_id": world.general, "title": "Plan", "markdown": "a"},
        client_name="ignored",
    )
    assert created.error is None, created.error and created.error.message
    assert created.outcome is not None
    page_id = uuid.UUID(str(created.outcome.data["page"]["id"]))
    updated = await invoke(
        principal, actor, "update_page", {"id": str(page_id), "markdown": "b", "mode": "append"}
    )
    assert updated.error is None, updated.error and updated.error.message
    noted = await invoke(
        principal, actor, "create_note", {"project_id": world.general, "text": "A note"}
    )
    assert noted.error is None, noted.error and noted.error.message
    assert noted.outcome is not None

    revisions = (
        await db.execute(
            select(PageRevision.agent, PageRevision.label).where(
                PageRevision.page_id == page_id, PageRevision.label.is_not(None)
            )
        )
    ).all()
    assert len(revisions) == 2
    assert {agent for agent, _ in revisions} == {PageRevisionAgent.ASSISTANT}
    assert {label for _, label in revisions} == {"Written by Ask Syna, as confirmed by the person"}

    note = await db.get(MemoryItem, uuid.UUID(str(noted.outcome.data["item"]["id"])))
    assert note is not None
    assert (note.source_type, note.client_name, note.created_by_token_id) == (
        "assistant",
        "Ask Syna",
        None,
    )

    entries = (
        await db.scalars(
            select(AuditEvent)
            .where(AuditEvent.action.in_(["assistant.write", "mcp.write"]))
            .order_by(AuditEvent.created_at)
        )
    ).all()
    assert [(entry.action, entry.details["tool"]) for entry in entries] == [
        ("assistant.write", "create_page"),
        ("assistant.write", "update_page"),
        ("assistant.write", "create_note"),
    ]
    for entry in entries:
        assert entry.actor_user_id == world.editor.id
        assert entry.actor_token_id is None
        assert entry.details["session_id"] == str(principal.session_id)
        assert entry.details["conversation_id"] == str(conversation_id)
        assert entry.details["proposal_id"] == str(proposal_id)
        assert entry.details["client_name"] == "Ask Syna"
        assert "token_id" not in entry.details


async def test_an_agents_writes_stay_audited_as_mcp_writes(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, principal = await _token(api, world.editor)

    noted = await invoke(
        principal,
        tools.MCP,
        "create_note",
        {"project_id": world.general, "text": "A note"},
        client_name="Agent 1.0",
    )

    assert noted.outcome is not None
    note = await db.get(MemoryItem, uuid.UUID(str(noted.outcome.data["item"]["id"])))
    assert note is not None
    assert (note.source_type, note.client_name) == ("mcp", "Agent 1.0")
    entry = await db.scalar(select(AuditEvent).where(AuditEvent.action == "mcp.write"))
    assert entry is not None
    assert entry.details == {
        "tool": "create_note",
        "token_id": str(principal.token_id),
        "client_name": "Agent 1.0",
    }
