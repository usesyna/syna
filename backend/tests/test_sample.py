"""The demo of the sample company, seeded once for the whole module.

Every test reads the same instance: the accounts of ``syna demo seed`` around
the English sample company. The tables are emptied once, after the last test.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from syna.auth.models import PersonalAccessToken, User, UserKind
from syna.automations.models import AutomationRun
from syna.comments import targets as comment_targets
from syna.comments.models import Comment, CommentThread
from syna.config import get_settings
from syna.connections.models import (
    Connection,
    ConnectionRun,
    ConnectionState,
    DeliveryStatus,
    RunStatus,
    WebhookDelivery,
)
from syna.db import SessionLocal
from syna.main import app
from syna.memory.models import FactOrigin, MemoryItem, MemoryKind, ReviewStatus
from syna.messaging.integration_models import Bot, ConversationBot
from syna.messaging.models import (
    AuthorKind,
    Conversation,
    ConversationKind,
    ConversationMember,
    Message,
    MessageReaction,
    ScheduledMessage,
    ScheduledState,
)
from syna.pages import document
from syna.pages.models import Page, PageKind, PageReference, PageRevision, PageRevisionKind
from syna.permissions import UNLIMITED_CLEARANCE
from syna.sample import content, demo
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import (
    Project,
    ProjectMember,
    Role,
    Workspace,
    WorkspaceKind,
    WorkspaceMember,
)

from .conftest import PASSWORD, clean_state
from .search_support import run_jobs

DATA = content.load("en")
PAGE_TITLES = {
    page["key"]: page["title"] for page in [*DATA["pages"]["pages"], *DATA["embeds"]["pages"]]
}
ITEM_TITLES = {item["key"]: item["title"] for item in DATA["memory"]["ingested"]}


@pytest.fixture(autouse=True)
async def _clean_state() -> None:
    """The module shares one demo: nothing is emptied between its tests."""


@pytest.fixture(scope="module")
async def seeded() -> AsyncIterator[demo.DemoResult]:
    async with SessionLocal() as session:
        result = await demo.seed(session, password=PASSWORD)
    yield result
    await clean_state()


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def _client(persona: str) -> AsyncClient:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1")
    response = await client.post(
        "/auth/login", json={"email": demo.email_of(persona), "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
async def clients(seeded: demo.DemoResult) -> AsyncIterator[dict[str, AsyncClient]]:
    clients = {
        persona: await _client(persona) for persona in ("admin", "writer", "reader", "support")
    }
    yield clients
    for client in clients.values():
        await client.aclose()


async def _page(db: AsyncSession, workspace_id: uuid.UUID, key: str) -> Page:
    return await db.scalar(
        select(Page).where(Page.workspace_id == workspace_id, Page.title == PAGE_TITLES[key])
    )


async def _item(db: AsyncSession, workspace_id: uuid.UUID, key: str) -> MemoryItem:
    return await db.scalar(
        select(MemoryItem).where(
            MemoryItem.workspace_id == workspace_id, MemoryItem.title == ITEM_TITLES[key]
        )
    )


async def _user(db: AsyncSession, persona: str) -> User:
    return await db.scalar(select(User).where(User.email == demo.email_of(persona)))


async def _search(client: AsyncClient, query: str) -> list[dict]:
    response = await client.get("/search", params={"q": query, "limit": 50})
    assert response.status_code == 200, response.text
    return response.json()["hits"]


async def test_every_persona_has_its_account_role_and_clearance(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    assert {account.persona for account in seeded.accounts} == {
        "operator",
        "admin",
        "writer",
        "reader",
        "support",
        "solo",
    }
    assert all(account.password == PASSWORD for account in seeded.accounts)
    assert all(account.email.endswith("@demo.example") for account in seeded.accounts)
    operator = await _user(db, "operator")
    assert operator.is_instance_admin

    rows = await db.execute(
        select(User.email, WorkspaceMember.role, WorkspaceMember.clearance_rank)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == seeded.workspace_id)
    )
    members = {email.split("@")[0]: (role, clearance) for email, role, clearance in rows}
    assert members == {
        "admin": (Role.OWNER, 30),
        "writer": (Role.EDITOR, 20),
        "reader": (Role.VIEWER, 10),
        "support": (Role.VIEWER, 10),
    }
    support = await _user(db, "support")
    project_roles = await db.execute(
        select(Project.name, ProjectMember.role)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == support.id)
    )
    assert project_roles.all() == [("Customer support", Role.EDITOR)]

    token = await db.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.user_id == (await _user(db, "admin")).id
        )
    )
    assert (token.read_only, token.max_level_rank, token.workspace_id) == (
        True,
        10,
        seeded.workspace_id,
    )
    assert seeded.token is not None


async def test_the_sample_company_is_complete(seeded: demo.DemoResult, db: AsyncSession) -> None:
    workspace_id = seeded.workspace_id
    workspace = await db.get(Workspace, workspace_id)
    assert workspace.is_sample
    assert workspace.name == "Larchwood"
    projects = set(
        await db.scalars(select(Project.name).where(Project.workspace_id == workspace_id))
    )
    assert projects == {
        "General",
        "Dispatch 3.0 launch",
        "Customer support",
        "Engineering",
        "People and operations",
    }

    pages = list(
        await db.scalars(
            select(Page)
            .where(Page.workspace_id == workspace_id)
            .options(undefer(Page.content_text))
        )
    )
    # Documents; the database and its rows are checked on their own.
    docs = [page for page in pages if page.kind is PageKind.DOC]
    live = [page for page in docs if page.trashed_at is None]
    assert 25 <= len(live) <= 35
    assert [page.title for page in pages if page.trashed_at] == [PAGE_TITLES["launch-date-options"]]
    assert all(page.content_text for page in docs)
    launch_plan = await _page(db, workspace_id, "launch-plan")
    assert launch_plan.icon == "🚀"
    assert all(page.icon for page in live if page.parent_id is None)
    labels = await db.scalars(
        select(PageRevision.label).where(
            PageRevision.page_id == launch_plan.id, PageRevision.kind == PageRevisionKind.MANUAL
        )
    )
    assert set(labels) == {"First draft", "After the pilot review"}

    items = list(
        await db.scalars(
            select(MemoryItem).where(
                MemoryItem.workspace_id == workspace_id, MemoryItem.kind != MemoryKind.PAGE
            )
        )
    )
    assert 60 <= len(items) <= 100
    assert {item.source_type for item in items} == {
        "manual",
        "upload",
        "ingest",
        "webhook",
        "github",
        "automation",
    }
    assert {"message", "transcript", "email", "document", "issue", "pull_request"} <= {
        item.item_type for item in items
    }
    facts = [item for item in items if item.kind is MemoryKind.FACT]
    assert sum(fact.review_status is ReviewStatus.PENDING for fact in facts) >= 3
    assert sum(fact.verified for fact in facts) >= 3
    assert any(
        f.origin is FactOrigin.AUTO and f.review_status is ReviewStatus.APPROVED for f in facts
    )
    assert [item.title for item in items if item.trashed_at] == [
        next(n["title"] for n in DATA["memory"]["notes"] if n["key"] == "note-launch-date-guess")
    ]
    assert len([item for item in items if item.audience_id]) == 1
    assert any(item.summary for item in items)
    occurred = sorted(item.occurred_at for item in items if item.source_type != "manual")
    assert (occurred[-1] - occurred[0]).days > 60

    connections = {
        c.connector_key: c
        for c in await db.scalars(select(Connection).where(Connection.workspace_id == workspace_id))
    }
    assert connections["webhook"].state is ConnectionState.ACTIVE
    delivered = await db.scalars(
        select(WebhookDelivery.status).where(
            WebhookDelivery.connection_id == connections["webhook"].id
        )
    )
    assert list(delivered) == [DeliveryStatus.PROCESSED] * len(
        DATA["sources"]["helpdesk"]["tickets"]
    )
    assert connections["github"].state is ConnectionState.PAUSED
    # Seeded with the default settings (no host allowed beyond public ones), against a
    # reserved name that no network resolves, should anyone resume it.
    assert get_settings().connector_allowed_hosts == []
    assert urlsplit(connections["github"].config["api_url"]).hostname.endswith(".example")
    run = await db.scalar(
        select(ConnectionRun).where(ConnectionRun.connection_id == connections["github"].id)
    )
    assert run.status is RunStatus.SUCCEEDED
    assert run.created >= 15
    assert run.failed == 0

    board = await db.scalar(
        select(Whiteboard)
        .where(Whiteboard.workspace_id == workspace_id, Whiteboard.parent_page_id.is_(None))
        .options(undefer(Whiteboard.content_json))
    )
    kinds = {element["type"] for element in board.content_json["elements"]}
    assert kinds == {"rectangle", "arrow", "text"}


async def test_connection_history_is_shown_only_to_who_reads_everything(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    """Totals count items a persona below the top level may not know exist: none gets them."""
    connections = list(
        await db.scalars(select(Connection).where(Connection.workspace_id == seeded.workspace_id))
    )
    assert connections
    for connection in connections:
        for persona in ("writer", "reader", "support"):
            for history in ("runs", "deliveries"):
                refused = await clients[persona].get(f"/connections/{connection.id}/{history}")
                assert refused.status_code in (403, 404), refused.text
        runs = await clients["admin"].get(f"/connections/{connection.id}/runs")
        assert all(run["created"] is not None for run in runs.json()["items"])
        deliveries = await clients["admin"].get(f"/connections/{connection.id}/deliveries")
        assert all(delivery["event_count"] is not None for delivery in deliveries.json())


async def test_every_citation_and_mention_resolves(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    pages = list(
        await db.scalars(
            select(Page)
            .where(Page.workspace_id == seeded.workspace_id)
            .options(undefer(Page.content_text), undefer(Page.content_json))
        )
    )
    page_ids = {page.id for page in pages}
    cited: set[uuid.UUID] = set()
    for page in pages:
        assert "{{" not in page.content_text, page.title
        items, mentioned = document.references(page.content_json)
        assert mentioned <= page_ids, page.title
        cited |= items
    found = set(await db.scalars(select(MemoryItem.id).where(MemoryItem.id.in_(cited))))
    assert found == cited
    assert len(cited) > 40
    # The references are recorded, so backlinks and "cited in" are populated.
    references = await db.scalar(
        select(func.count()).select_from(PageReference).where(PageReference.page_id.in_(page_ids))
    )
    assert references > 100


async def test_levels_are_as_intended_and_within_each_author_clearance(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    workspace_id = seeded.workspace_id
    expected = {
        "welcome": 0,
        "release-notes": 0,
        "help-faq": 0,
        "launch-plan": 10,
        "pricing": 20,
        "contract-harbourline": 20,
        "incident-export-links": 20,
        "hiring-plan": 20,
        "salary-bands": 30,
    }
    for key, rank in expected.items():
        assert (await _page(db, workspace_id, key)).level_rank == rank, key

    clearance = {
        user_id: UNLIMITED_CLEARANCE if role is Role.OWNER else rank
        for user_id, role, rank in await db.execute(
            select(
                WorkspaceMember.user_id, WorkspaceMember.role, WorkspaceMember.clearance_rank
            ).where(WorkspaceMember.workspace_id == workspace_id)
        )
    }
    for title, level, author in await db.execute(
        select(Page.title, Page.level_rank, Page.created_by_id).where(
            Page.workspace_id == workspace_id
        )
    ):
        assert level <= clearance[author], title
    for title, level, author in await db.execute(
        select(MemoryItem.title, MemoryItem.level_rank, MemoryItem.created_by_user_id).where(
            MemoryItem.workspace_id == workspace_id, MemoryItem.created_by_user_id.is_not(None)
        )
    ):
        assert level <= clearance[author], title


async def test_the_reader_cannot_find_or_open_what_is_above_their_clearance(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    workspace_id = seeded.workspace_id
    contract = await _page(db, workspace_id, "contract-harbourline")
    salaries = await _page(db, workspace_id, "salary-bands")
    renewal = await _item(db, workspace_id, "email-harbourline-renewal")
    reader, writer, admin = clients["reader"], clients["writer"], clients["admin"]

    for query in ("Harbourline renewal 24 months", "salary bands", "export links incident"):
        assert all(hit["level_rank"] <= 10 for hit in await _search(reader, query)), query
    for target in (f"/pages/{contract.id}", f"/pages/{salaries.id}", f"/memory/items/{renewal.id}"):
        assert (await reader.get(target)).status_code == 404, target
    projects = await reader.get(f"/workspaces/{workspace_id}/projects")
    assert "People and operations" not in {project["name"] for project in projects.json()}

    hits = await _search(writer, "Harbourline renewal 24 months")
    assert str(renewal.id) in {hit["item_id"] for hit in hits}
    assert (await writer.get(f"/pages/{contract.id}")).status_code == 200
    assert (await writer.get(f"/memory/items/{renewal.id}")).status_code == 200
    assert (await writer.get(f"/pages/{salaries.id}")).status_code == 404
    assert (await admin.get(f"/pages/{salaries.id}")).status_code == 200


async def test_the_private_conversation_is_only_for_its_participants(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    conversation = await _item(db, seeded.workspace_id, "chat-private-escalation")
    assert conversation.audience_id is not None
    for persona, status in (("writer", 200), ("support", 200), ("admin", 404), ("reader", 404)):
        response = await clients[persona].get(f"/memory/items/{conversation.id}")
        assert response.status_code == status, persona
    for persona in ("admin", "reader"):
        hits = await _search(clients[persona], "operations director other tools")
        assert str(conversation.id) not in {hit["item_id"] for hit in hits}, persona


async def test_text_search_works_as_soon_as_it_is_created(
    seeded: demo.DemoResult, clients: dict[str, AsyncClient]
) -> None:
    response = await clients["writer"].get("/search", params={"q": "idempotency key", "limit": 50})
    page = response.json()
    assert page["mode"] == "text"
    kinds = {(hit["kind"], hit["source_type"]) for hit in page["hits"]}
    assert {("page", "page"), ("source", "github"), ("fact", "manual")} <= kinds


async def test_the_agent_token_reads_up_to_the_internal_level(seeded: demo.DemoResult) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test/api/v1",
        headers={"Authorization": f"Bearer {seeded.token}"},
    ) as agent:
        hits = await _search(agent, "Harbourline")
        assert hits
        assert all(hit["level_rank"] <= 10 for hit in hits)
        response = await agent.post("/memory/items", json={"title": "x", "body": "y"})
        assert response.status_code in (403, 422)


async def test_the_solo_user_has_a_private_second_brain(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    solo = await _user(db, "solo")
    workspace_id = await db.scalar(
        select(Workspace.id)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == solo.id, Workspace.kind == WorkspaceKind.PERSONAL)
    )
    pages = await db.scalar(
        select(func.count()).select_from(Page).where(Page.workspace_id == workspace_id)
    )
    notes = await db.scalar(
        select(func.count())
        .select_from(MemoryItem)
        .where(MemoryItem.workspace_id == workspace_id, MemoryItem.item_type == "note")
    )
    assert (pages, notes) == (3, 4)


async def test_seeding_again_changes_nothing(seeded: demo.DemoResult, db: AsyncSession) -> None:
    users_before = await db.scalar(select(func.count()).select_from(User))
    workspaces_before = await db.scalar(select(func.count()).select_from(Workspace))
    tokens_before = await db.scalar(select(func.count()).select_from(PersonalAccessToken))

    again = await demo.seed(db)

    assert again.workspace_id == seeded.workspace_id
    assert again.token is None
    assert all(account.password is None for account in again.accounts)
    assert await db.scalar(select(func.count()).select_from(User)) == users_before
    assert await db.scalar(select(func.count()).select_from(Workspace)) == workspaces_before
    assert await db.scalar(select(func.count()).select_from(PersonalAccessToken)) == tokens_before
    await (await _client("reader")).aclose()  # The password is the one set the first time.


# --- What the newer domains add -----------------------------------------------


async def _database(db: AsyncSession, workspace_id: uuid.UUID, title: str) -> Page:
    return await db.scalar(
        select(Page).where(
            Page.workspace_id == workspace_id, Page.kind == PageKind.DATABASE, Page.title == title
        )
    )


async def test_the_launch_project_has_a_feedback_database(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    database = await _database(db, seeded.workspace_id, "Pilot feedback tracker")
    assert database.parent_id == (await _page(db, seeded.workspace_id, "launch-plan")).id
    described = (await clients["writer"].get(f"/databases/{database.id}")).json()
    types = {prop["name"]: prop["type"] for prop in described["properties"]}
    assert {"select", "person", "date", "checkbox", "number", "status"} <= set(types.values())
    views = {view["name"]: view for view in described["views"]}
    assert views["Table"]["layout"] == "table"
    assert views["By status"]["layout"] == "board"
    status = next(p["id"] for p in described["properties"] if p["name"] == "Status")
    assert views["By status"]["config"]["group_by"] == status
    rows = list(
        await db.scalars(
            select(Page)
            .where(Page.parent_id == database.id, Page.kind == PageKind.ROW)
            .options(undefer(Page.content_text))
        )
    )
    assert 12 <= len(rows) <= 20
    [with_body] = [row for row in rows if row.content_text]
    assert "idempotency key" in with_body.content_text
    # The writer sees every row; customer success, below Restricted, one less.
    restricted = [row for row in rows if row.level_rank > 10]
    assert len(restricted) == 1
    seen = await clients["writer"].post(f"/databases/{database.id}/query", json={"limit": 100})
    read = await clients["reader"].post(f"/databases/{database.id}/query", json={"limit": 100})
    assert len(seen.json()["rows"]) == len(rows)
    assert len(read.json()["rows"]) == len(rows) - 1
    assert (await clients["reader"].get(f"/database-rows/{restricted[0].id}")).status_code == 404
    assert all(hit["level_rank"] <= 10 for hit in await _search(clients["reader"], "regions"))


async def test_pages_carry_comment_threads(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    workspace_id = seeded.workspace_id
    threads = list(
        await db.scalars(select(CommentThread).where(CommentThread.workspace_id == workspace_id))
    )
    assert len(threads) == 3
    [anchored] = [thread for thread in threads if thread.anchored]
    plan = await db.scalar(
        select(Page.content_json).where(
            Page.id == (await _page(db, workspace_id, "launch-plan")).id
        )
    )
    assert str(anchored.id) in comment_targets.anchors(plan)
    assert len([thread for thread in threads if thread.resolved_at]) == 1
    mentioned = await db.scalars(
        select(Comment.mentioned_user_ids).where(Comment.thread_id == anchored.id)
    )
    assert (await _user(db, "support")).id in {user for ids in mentioned for user in ids}
    pricing = await _page(db, workspace_id, "pricing")
    [hidden] = [thread for thread in threads if thread.target_id == pricing.id]
    assert (await clients["reader"].get(f"/comment-threads/{hidden.id}")).status_code == 404
    assert (await clients["writer"].get(f"/comment-threads/{hidden.id}")).status_code == 200
    shown = (await clients["reader"].get(f"/comment-threads/{anchored.id}")).json()
    assert shown["thread"]["detached"] is False
    # Anchoring a reader's thread marks the text but is not their edit: the page was
    # last edited by the person who wrote it, never by someone who can only read it.
    launch_plan = await _page(db, workspace_id, "launch-plan")
    assert launch_plan.updated_by_id == (await _user(db, "writer")).id


async def test_rules_and_the_living_block_wait_quietly_for_a_model(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    workspace_id = seeded.workspace_id
    await run_jobs()  # Whatever the seeding queued, as the worker would run it without a model.
    listed = await clients["admin"].get(f"/workspaces/{workspace_id}/automation-rules")
    rules = {rule["name"]: rule for rule in listed.json()}
    assert rules["Sort support tickets"]["action"]["type"] == "classify"
    assert rules["Sort support tickets"]["state"] == "waiting_for_model"
    assert rules["Weekly launch digest"]["enabled"] is False
    block_rule = next(rule for rule in rules.values() if rule["action"]["type"] == "living_block")
    assert block_rule["state"] == "waiting_for_model"
    assert await db.scalar(select(func.count()).select_from(AutomationRun)) == 0
    plan = await _page(db, workspace_id, "launch-plan")
    blocks = (await clients["reader"].get(f"/pages/{plan.id}/living-blocks")).json()
    assert [(b["rule_id"], b["state"], b["generated_at"]) for b in blocks] == [
        (block_rule["id"], "waiting_for_model", None)
    ]
    snapshot = await db.scalar(select(Page.content_json).where(Page.id == plan.id))
    pending, statuses = [snapshot], []
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if node.get("type") == "livingBlock":
                statuses.append(node["attrs"]["status"])
            pending.extend(node.get("content") or [])
    assert statuses == ["pending"]


async def test_the_owner_has_saved_answers_that_cite_the_company(
    seeded: demo.DemoResult, clients: dict[str, AsyncClient]
) -> None:
    admin = clients["admin"]
    conversations = (await admin.get("/ask/conversations")).json()["items"]
    assert len(conversations) == 2
    for conversation in conversations:
        shown = (await admin.get(f"/ask/conversations/{conversation['id']}")).json()
        for turn in shown["turns"]:
            assert (turn["outcome"], turn["withheld"]) == ("answered", False)
            assert turn["model"] is None
            assert {source["state"] for source in turn["sources"]} == {"available"}
            assert "[1]" in turn["answer"]
    assert (await clients["reader"].get("/ask/conversations")).json()["items"] == []


async def test_the_sample_connections_never_queue_a_sync_of_their_own(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    """Only the pretend import runs: a worker must never sync them against a real service."""
    connections = list(
        await db.scalars(select(Connection).where(Connection.workspace_id == seeded.workspace_id))
    )
    assert connections
    queued = await db.execute(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'connections.sync'")
    )
    queued_ids = {row.args.get("connection_id") for row in queued}
    for connection in connections:
        assert str(connection.id) not in queued_ids
        assert connection.next_sync_at is None


# --- Databases of a software company -------------------------------------------


def _plain(value):
    """A computed cell is ``{"type", "value"}``; the others are the value itself."""
    return value["value"] if isinstance(value, dict) and "type" in value else value


async def _view_rows(client: AsyncClient, database: Page, view: str | None = None) -> list[dict]:
    described = (await client.get(f"/databases/{database.id}")).json()
    body = {"limit": 100}
    if view:
        body["view_id"] = next(v["id"] for v in described["views"] if v["name"] == view)
    response = await client.post(f"/databases/{database.id}/query", json=body)
    assert response.status_code == 200, response.text
    return response.json()["rows"]


async def test_the_launch_tasks_have_a_board_a_calendar_and_calculations(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    tasks = await _database(db, seeded.workspace_id, "Launch tasks")
    assert tasks.parent_id == (await _page(db, seeded.workspace_id, "launch-plan")).id
    described = (await clients["writer"].get(f"/databases/{tasks.id}")).json()
    properties = {prop["name"]: prop for prop in described["properties"]}
    assert properties["Status"]["type"] == "select"
    assert {"person", "date", "number", "formula", "relation"} <= {
        prop["type"] for prop in properties.values()
    }
    views = {view["name"]: view for view in described["views"]}
    assert {name: view["layout"] for name, view in views.items()} == {
        "Table": "table",
        "By status": "board",
        "Calendar": "calendar",
    }
    assert views["By status"]["config"]["group_by"] == properties["Status"]["id"]
    assert views["Calendar"]["config"]["date_property"] == properties["Due"]["id"]
    assert set(views["Table"]["config"]["calculations"].values()) == {"count", "sum"}

    rows = await _view_rows(clients["writer"], tasks)
    assert 15 <= len(rows) <= 30
    # A formula marks the open tasks, and the table sums it and the estimates.
    opened = {row["title"]: _plain(row["values"][properties["Open"]["id"]]) for row in rows}
    assert opened["Go/no-go meeting"] == 1
    assert opened["Pricing for existing customers"] == 0
    calculated = await clients["writer"].post(
        f"/databases/{tasks.id}/calculations", json={"view_id": views["Table"]["id"]}
    )
    assert calculated.status_code == 200, calculated.text
    sums = {entry["property"]: entry["value"] for entry in calculated.json()["results"]}
    assert sums["title"] == len(rows)
    assert sums[properties["Estimate"]["id"]] == sum(
        row["values"].get(properties["Estimate"]["id"], 0) for row in rows
    )
    assert sums[properties["Open"]["id"]] == sum(opened.values())
    row_pages = await db.scalars(
        select(Page)
        .where(Page.parent_id == tasks.id, Page.kind == PageKind.ROW)
        .options(undefer(Page.content_text))
    )
    assert len([row for row in row_pages if row.content_text]) >= 2


async def test_the_customers_relate_to_the_tasks_and_roll_up_what_is_open(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    customers = await _database(db, seeded.workspace_id, "Customers and renewals")
    described = (await clients["writer"].get(f"/databases/{customers.id}")).json()
    properties = {prop["name"]: prop for prop in described["properties"]}
    assert properties["Tasks"]["type"] == "relation"
    assert properties["Tasks"]["config"]["two_way"] is True
    assert properties["Open tasks"]["config"]["function"] == "sum"
    assert properties["Yearly value"]["type"] == "formula"
    rows = {row["title"]: row for row in await _view_rows(clients["writer"], customers)}
    assert 15 <= len(rows) <= 30
    harbourline = rows["Harbourline Facilities"]["values"]
    assert len(harbourline[properties["Tasks"]["id"]]) == 8
    assert _plain(harbourline[properties["Open tasks"]["id"]]) == 5
    assert _plain(harbourline[properties["Yearly value"]["id"]]) == 3650 * 12

    # Commercial: above what customer success reads. The tasks stay readable, without the link.
    assert customers.level_rank == 20
    assert (await clients["reader"].get(f"/databases/{customers.id}")).status_code == 404
    tasks = await _database(db, seeded.workspace_id, "Launch tasks")
    seen = await _view_rows(clients["reader"], tasks)
    assert len(seen) == len(await _view_rows(clients["writer"], tasks))
    tasks_schema = (await clients["reader"].get(f"/databases/{tasks.id}")).json()["properties"]
    back = next(prop for prop in tasks_schema if prop["type"] == "relation")
    assert all(not row["values"].get(back["id"]) for row in seen)


# --- A whiteboard under a page, and pages that embed things ---------------------


def _blocks(node: dict) -> list[dict]:
    """The leaves of a page document that are not text, in order."""
    found = []
    for child in node.get("content") or []:
        if child.get("type") in ("paragraph", "whiteboard", "databaseView", "heading"):
            found.append(child)
        else:
            found += _blocks(child)
    return found


async def test_a_whiteboard_is_nested_under_the_release_process_and_embedded_in_a_page(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    workspace_id = seeded.workspace_id
    process = await _page(db, workspace_id, "release-process")
    board = await db.scalar(
        select(Whiteboard)
        .where(Whiteboard.workspace_id == workspace_id, Whiteboard.parent_page_id == process.id)
        .options(undefer(Whiteboard.content_json))
    )
    assert board.title == "The path of a release candidate"
    shapes = [e for e in board.content_json["elements"] if e["type"] in ("rectangle", "ellipse")]
    assert len(shapes) == 12
    assert len([e for e in board.content_json["elements"] if e["type"] == "text"]) >= 12
    children = (await clients["reader"].get(f"/pages/{process.id}/children")).json()
    assert [(node["node"], node["title"]) for node in children if node["node"] == "whiteboard"] == [
        ("whiteboard", board.title)
    ]

    summary = await _page(db, workspace_id, "release-summary")
    assert summary.parent_id == (await _page(db, workspace_id, "engineering-handbook")).id
    content = await db.scalar(select(Page.content_json).where(Page.id == summary.id))
    kinds = [block["type"] for block in _blocks(content) if block["type"] != "heading"]
    assert kinds == ["paragraph", "whiteboard", "paragraph"]
    block = next(block for block in _blocks(content) if block["type"] == "whiteboard")
    assert block["attrs"]["whiteboardId"] == str(board.id)
    references = (await clients["reader"].get(f"/pages/{summary.id}/references")).json()
    assert [(w["whiteboard_id"], w["state"]) for w in references["whiteboards"]] == [
        (str(board.id), "available")
    ]
    backlinks = (await clients["reader"].get(f"/whiteboards/{board.id}/backlinks")).json()
    assert str(summary.id) in {link["id"] for link in backlinks}


async def test_the_status_page_shows_two_views_of_the_tasks_database(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    status_page = await _page(db, seeded.workspace_id, "work-status")
    tasks = await _database(db, seeded.workspace_id, "Launch tasks")
    content = await db.scalar(select(Page.content_json).where(Page.id == status_page.id))
    embeds = [block["attrs"] for block in _blocks(content) if block["type"] == "databaseView"]
    assert [attrs["databaseId"] for attrs in embeds] == [str(tasks.id)] * 2
    described = (await clients["reader"].get(f"/databases/{tasks.id}")).json()
    layouts = {view["id"]: view["layout"] for view in described["views"]}
    assert [layouts[attrs["viewId"]] for attrs in embeds] == ["board", "calendar"]
    references = (await clients["reader"].get(f"/pages/{status_page.id}/references")).json()
    assert {
        mention["page_id"] for mention in references["mentions"] if mention["kind"] == "database"
    } == {str(tasks.id)}
    # What the embedded view shows is read with the access of whoever reads the page.
    shown = await clients["reader"].post(
        f"/databases/{tasks.id}/query", json={"view_id": embeds[0]["viewId"]}
    )
    assert shown.status_code == 200
    assert len(shown.json()["rows"]) >= 15


# --- Conversations ---------------------------------------------------------------


async def _channels(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, Conversation]:
    rows = await db.scalars(
        select(Conversation).where(
            Conversation.workspace_id == workspace_id, Conversation.kind == ConversationKind.CHANNEL
        )
    )
    return {channel.name: channel for channel in rows}


async def test_the_company_talks_in_channels_at_the_levels_of_their_projects(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    channels = await _channels(db, seeded.workspace_id)
    projects = {
        project.id: project.name
        for project in await db.scalars(
            select(Project).where(Project.workspace_id == seeded.workspace_id)
        )
    }
    assert {
        name: (projects[channel.project_id], channel.level_rank, channel.is_private)
        for name, channel in channels.items()
    } == {
        "launch": ("Dispatch 3.0 launch", 10, False),
        "engineering": ("Engineering", 10, False),
        "go-no-go": ("Dispatch 3.0 launch", 10, True),
        # The project that holds the confidential pay data.
        "compensation": ("People and operations", 30, False),
    }
    total = await db.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.conversation_id.in_(
                select(Conversation.id).where(Conversation.workspace_id == seeded.workspace_id)
            )
        )
    )
    assert 38 <= total <= 46


async def test_the_history_of_a_channel_has_no_line_about_who_joined_today(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    """The people of the sample were in their channels all along: its history is what they
    wrote, in the order and at the times of the data, with no "joined" line of the load."""
    channels = await _channels(db, seeded.workspace_id)
    for name, channel in channels.items():
        history = list(
            await db.scalars(
                select(Message).where(Message.conversation_id == channel.id).order_by(Message.seq)
            )
        )
        assert [m for m in history if m.author_kind is AuthorKind.SYSTEM] == [], name
        moments = [m.created_at for m in history if m.thread_root_id is None]
        assert moments == sorted(moments), name
    # They are members all the same: whoever wrote in a channel is in it.
    launch = await db.scalar(
        select(func.count())
        .select_from(ConversationMember)
        .where(ConversationMember.conversation_id == channels["launch"].id)
    )
    assert launch >= 3


async def test_the_messages_are_spread_over_days_and_refer_to_the_company(
    seeded: demo.DemoResult, db: AsyncSession
) -> None:
    workspace_id = seeded.workspace_id
    channels = await _channels(db, workspace_id)
    everything = list(
        await db.scalars(
            select(Message).where(
                Message.conversation_id.in_(
                    select(Conversation.id).where(Conversation.workspace_id == workspace_id)
                )
            )
        )
    )
    now = datetime.now(UTC)
    assert all(message.created_at < now for message in everything)
    assert max(message.created_at for message in everything) > now - timedelta(days=2)
    assert min(message.created_at for message in everything) < now - timedelta(days=4)
    launch = [m for m in everything if m.conversation_id == channels["launch"].id]
    # Two threads with replies, a pinned message, reactions, mentions and links.
    roots = [m for m in everything if m.reply_count]
    assert sorted(m.reply_count for m in roots) == [4, 4]
    assert [m.conversation_id for m in everything if m.pinned_at] == [channels["launch"].id]
    reacted = await db.scalar(
        select(func.count())
        .select_from(MessageReaction)
        .where(MessageReaction.message_id.in_([m.id for m in launch]))
    )
    assert reacted >= 5
    kinds = {mention["type"] for m in everything for mention in m.mentions}
    assert {"user", "page", "memory"} <= kinds
    authors = {message.author_id for message in everything if message.author_id is not None}
    assert len(authors) >= 4
    for channel in channels.values():
        sequence = [m for m in everything if m.conversation_id == channel.id]
        ordered = sorted(sequence, key=lambda m: m.seq)
        assert [m.created_at for m in ordered] == sorted(m.created_at for m in ordered)


async def test_each_conversation_is_readable_by_exactly_who_its_level_and_members_allow(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    channels = await _channels(db, seeded.workspace_id)
    direct = await db.scalar(
        select(Conversation).where(
            Conversation.workspace_id == seeded.workspace_id,
            Conversation.kind == ConversationKind.DIRECT,
        )
    )
    expected = {
        "launch": {"admin": 200, "writer": 200, "reader": 200, "support": 200},
        "engineering": {"admin": 200, "writer": 200, "reader": 200, "support": 200},
        "go-no-go": {"admin": 200, "writer": 200, "reader": 404, "support": 200},
        "compensation": {"admin": 200, "writer": 404, "reader": 404, "support": 404},
    }
    for name, answers in expected.items():
        for persona, status in answers.items():
            response = await clients[persona].get(f"/conversations/{channels[name].id}/messages")
            assert response.status_code == status, (name, persona)
    # The direct conversation: its two people and nobody else.
    for persona, status in (("admin", 200), ("writer", 200), ("reader", 404), ("support", 404)):
        response = await clients[persona].get(f"/conversations/{direct.id}/messages")
        assert response.status_code == status, persona
    assert len(direct.participant_ids) == 2
    # What a conversation has in the memory is read by the same people.
    private = (await clients["writer"].get(f"/conversations/{channels['go-no-go'].id}")).json()
    assert private["is_private"] is True
    visible = {
        channel["name"]
        for channel in (
            await clients["reader"].get(f"/workspaces/{seeded.workspace_id}/channels")
        ).json()
    }
    assert visible == {"launch", "engineering"}


async def test_a_bot_announces_two_releases_and_a_message_waits_to_be_sent(
    seeded: demo.DemoResult, db: AsyncSession, clients: dict[str, AsyncClient]
) -> None:
    workspace_id = seeded.workspace_id
    channels = await _channels(db, workspace_id)
    bot = await db.scalar(select(Bot).where(Bot.workspace_id == workspace_id))
    assert bot.name == "Deploy bot"
    in_channels = list(
        await db.scalars(
            select(ConversationBot.conversation_id).where(ConversationBot.bot_id == bot.id)
        )
    )
    assert in_channels == [channels["engineering"].id]
    posted = list(
        await db.scalars(
            select(Message).where(
                Message.author_kind == AuthorKind.BOT, Message.author_id == bot.user_id
            )
        )
    )
    assert len(posted) == 2
    assert all("rc3" in (message.body or "") for message in posted)
    # It has no token: it posts only through the sample.
    assert not list(
        await db.scalars(
            select(PersonalAccessToken).where(PersonalAccessToken.user_id == bot.user_id)
        )
    )
    # A bot as an admin would have installed it and left it: active, its events off,
    # an account nobody can sign in to and that is no member of the workspace.
    assert (bot.deactivated_at, bot.events_url, bot.events_secret) == (None, None, None)
    assert (bot.events_paused_at, bot.failing_since, bot.failure_count) == (None, None, 0)
    account = await db.get_one(User, bot.user_id)
    assert (account.kind, account.is_active, account.password_hash) == (UserKind.BOT, True, None)
    assert not await db.scalar(
        select(func.count())
        .select_from(WorkspaceMember)
        .where(WorkspaceMember.user_id == bot.user_id)
    )
    shown = (await clients["admin"].get(f"/workspaces/{workspace_id}/bots")).json()
    assert [(row["name"], row["deactivated_at"]) for row in shown] == [("Deploy bot", None)]

    admin = await _user(db, "admin")
    pending = list(
        await db.scalars(
            select(ScheduledMessage).where(ScheduledMessage.workspace_id == workspace_id)
        )
    )
    assert [(row.author_id, row.conversation_id, row.state) for row in pending] == [
        (admin.id, channels["launch"].id, ScheduledState.PENDING)
    ]
    # Scheduled as a person at a browser would: no access token is behind it.
    assert pending[0].token_id is None
    assert pending[0].send_at > datetime.now(UTC)
    mine = (await clients["admin"].get(f"/workspaces/{workspace_id}/scheduled-messages")).json()
    assert len(mine) == 1
    assert (
        await clients["writer"].get(f"/workspaces/{workspace_id}/scheduled-messages")
    ).json() == []
