"""Project moves keep content and recheck access in its destination."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import health
from syna.ask.models import AskConversation, AskTurn, AskUnanswered
from syna.audiences import service as audiences
from syna.audit.models import AuditEvent
from syna.auth.models import UserSession
from syna.automations import engine as automation_engine
from syna.automations.models import AutomationRule, AutomationRun, RunStatus
from syna.claude_code.models import ClaudeCodeDatabase, ClaudeCodeInstall, ClaudeCodeReceipt
from syna.comments.models import CommentThread
from syna.connections import service as connections
from syna.connections.models import Connection, ConnectionScope
from syna.databases.models import DatabaseForm
from syna.favourites.models import Favourite
from syna.imports.models import Import, ImportAsset, ImportState
from syna.imports.plan import ImportFormat
from syna.memory import service as memory
from syna.memory.content import SourceItem
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind, TrashReason
from syna.pages import dependencies, realtime
from syna.pages.models import (
    ContentDependency,
    Page,
    PageContributor,
    PageRevision,
    PageRevisionKind,
    PurgedTarget,
)
from syna.realtime.models import RealtimeEvent
from syna.sites.models import PublicSite, site_slug_reservations
from syna.storage.models import Attachment, AttachmentPurpose
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.realtime import rooms as board_rooms
from syna.workspaces import project_transfer, trash
from syna.workspaces.models import Project

from .automation_support import create_rule
from .conftest import Api, World, wait_until_blocked
from .connection_fakes import install
from .database_support import add_property, create_database, create_row, get_row
from .messaging import add_member, create_channel, post
from .search_support import imported, note
from .test_automations_living import add_block
from .test_comments import open_thread
from .test_comments import text as comment_text
from .test_connections_engine import TOKEN, WEBHOOK_SECRET, connect
from .test_pages import create as create_page
from .test_pages_realtime import Collaborator, Server
from .test_sharing import allow
from .test_sites import publish
from .test_whiteboards import create as create_board


def route(project_id: str) -> str:
    return f"/projects/{project_id}/merge-into"


async def test_project_merge_moves_content_and_restores_an_empty_project(
    world: World, api: Api, db: AsyncSession, monkeypatch
) -> None:
    owner = world.owner
    await allow(world)
    target = await api.create_project(owner, world.acme, "Destination", default_level_rank=30)
    assert (await owner.client.patch(f"/projects/{world.general}", json={"icon": "📚"})).is_success
    existing = await create_page(owner, target["id"], "Existing")
    first = await create_page(owner, world.general, "First", level_rank=0)
    last = await create_page(owner, world.general, "Last", level_rank=30)
    nested = await create_page(owner, world.general, "Nested", parent_id=first["id"], level_rank=20)
    database = await create_database(owner, world.general, parent_id=first["id"], level_rank=10)
    row = await create_row(owner, database)
    attached = await create_board(owner, world.general, parent_page_id=first["id"], level_rank=10)
    loose = await create_board(owner, world.general, level_rank=0)
    trashed = await create_page(owner, world.general, "Already trashed")
    assert (await owner.client.delete(f"/pages/{trashed['id']}")).is_success
    memo = await note(db, owner, world.general, "Note", "A note for the team.", level_rank=20)
    await dependencies.record(
        db, uuid.UUID(world.acme), "page", uuid.UUID(last["id"]), [uuid.UUID(first["id"])]
    )
    await db.commit()
    mirror_id = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == first["id"]
        )
    )
    fact = await memory.create_fact(
        db,
        owner.principal,
        body="A fact supported by both inputs.",
        evidence_ids=[memo.id, mirror_id],
    )
    await db.commit()
    install(monkeypatch)
    connection_id = await connect(db, world)
    imported_item = await imported(db, world.general, "Source item", connection_id=connection_id)
    rule = await create_rule(
        owner,
        world.acme,
        name="Summarize",
        project_id=world.general,
        trigger={"type": "manual"},
        conditions={"project_ids": [world.general]},
        action={"type": "summarise", "min_chars": 10},
    )
    db_url = f"/databases/{database['id']}"
    view = await owner.client.post(f"{db_url}/views", json={"name": "Intake", "layout": "form"})
    assert view.status_code == 201, view.text
    form_id = view.json()["id"]
    configured = await owner.client.put(
        f"{db_url}/forms/{form_id}",
        json={
            "fields": [{"property_id": "title", "property_type": "title", "required": True}],
        },
    )
    assert configured.is_success, configured.text
    await publish(world, actor=owner, root_id=None)

    shown = await owner.client.get(
        f"{route(world.general)}/preview", params={"target_project_id": target["id"]}
    )
    assert shown.status_code == 200, shown.text
    assert shown.json() == {
        "source_name": "General",
        "counts": {
            "pages": 3,
            "databases": 1,
            "whiteboards": 2,
            "memory_items": 3,
            "connections": 1,
            "automations": 1,
            "forms": 1,
            "sites": 1,
        },
        "gained_total": 0,
        "gained_access": [],
        "blockers": [],
        "level_mapping": [],
        "people_not_in_destination": [],
        "people_not_in_destination_count": 0,
    }
    response = await owner.client.post(
        route(world.general),
        json={
            "target_project_id": target["id"],
            "confirm_name": "General",
        },
    )
    assert response.status_code == 200, response.text
    container_id = uuid.UUID(response.json()["container_page_id"])
    source_id, target_id = uuid.UUID(world.general), uuid.UUID(target["id"])
    assert response.json()["target_project_id"] == target["id"]
    container = await db.get_one(Page, container_id)
    assert (
        container.title,
        container.icon,
        container.project_id,
        container.parent_id,
        container.level_rank,
    ) == ("General", "📚", target_id, None, 0)
    assert container.position > (await db.get_one(Page, uuid.UUID(existing["id"]))).position
    assert list(
        await db.scalars(
            select(Page.id)
            .where(Page.parent_id == container_id, Page.trashed_at.is_(None))
            .order_by(Page.position)
        )
    ) == [uuid.UUID(first["id"]), uuid.UUID(last["id"])]
    for entry, parent in (
        (nested, first["id"]),
        (database, first["id"]),
        (row, database["id"]),
        (trashed, str(container_id)),
    ):
        page = await db.get_one(Page, uuid.UUID(entry["id"]))
        assert (page.project_id, str(page.parent_id)) == (target_id, parent)
    assert (await db.get_one(Page, uuid.UUID(trashed["id"]))).trashed_at is not None
    assert (await db.get_one(Page, uuid.UUID(nested["id"]))).level_rank == 20
    assert (await db.get_one(Page, uuid.UUID(last["id"]))).level_rank == 30
    assert await db.scalar(
        select(ContentDependency.id).where(ContentDependency.target_id == uuid.UUID(last["id"]))
    )
    for entry, parent in ((attached, first["id"]), (loose, str(container_id))):
        board = await db.get_one(Whiteboard, uuid.UUID(entry["id"]))
        assert (board.project_id, str(board.parent_page_id), board.level_rank) == (
            target_id,
            parent,
            entry["level_rank"],
        )
    for item_id in (memo.id, fact.id, mirror_id, imported_item.id):
        assert (
            await db.get_one(MemoryItem, item_id, populate_existing=True)
        ).project_id == target_id
    assert set(
        (
            await db.execute(
                select(FactEvidence.project_id, FactEvidence.source_id).where(
                    FactEvidence.fact_id == fact.id
                )
            )
        ).all()
    ) == {(target_id, memo.id), (target_id, mirror_id)}
    assert (
        await db.get_one(Connection, connection_id, populate_existing=True)
    ).project_id == target_id
    moved_rule = await db.get_one(AutomationRule, uuid.UUID(rule["id"]))
    assert moved_rule.project_id == target_id
    assert moved_rule.conditions["project_ids"] == [str(target_id)]
    assert (await db.get_one(DatabaseForm, uuid.UUID(form_id))).project_id == target_id
    site = await db.scalar(select(PublicSite).where(PublicSite.project_id == target_id))
    assert site is not None
    assert site.published_at is None
    assert site.root_id == container.id
    assert (
        await db.scalar(
            select(site_slug_reservations.c.project_id).where(
                site_slug_reservations.c.slug == site.slug
            )
        )
        == target_id
    )
    source = await db.get_one(Project, source_id)
    assert source.trashed_at is not None
    assert not source.is_default
    assert (await api.default_project(owner, world.acme))["id"] == target["id"]
    event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "project.merged_into"))
    assert event.details == {"target_project_id": target["id"], "counts": shown.json()["counts"]}
    assert (await owner.client.post(f"/trash/project/{world.general}/restore")).is_success
    for model in (
        Page,
        Whiteboard,
        MemoryItem,
        Connection,
        AutomationRule,
        DatabaseForm,
        PublicSite,
    ):
        assert (
            await db.scalar(
                select(func.count()).select_from(model).where(model.project_id == source_id)
            )
            == 0
        )
    assert (await api.default_project(owner, world.acme))["id"] == target["id"]


async def test_preview_counts_people_by_effective_clearance(world: World, db: AsyncSession) -> None:
    await create_page(world.owner, world.secret, "For editors", level_rank=10)
    await create_page(world.owner, world.secret, "For owners", kind="html", level_rank=30)
    response = await world.owner.client.get(
        f"{route(world.secret)}/preview",
        params={
            "target_project_id": world.general,
        },
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["counts"]["pages"] == 2
    assert preview["gained_total"] == 1
    assert preview["gained_access"] == [{"role": "editor", "clearance_rank": 10, "count": 1}]
    assert (await db.get_one(Project, uuid.UUID(world.secret))).trashed_at is None


async def test_a_project_with_a_branch_too_large_says_which_and_merges_once_it_is_split(
    world: World, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("syna.pages.service.MAX_PAGES_TO_ANOTHER_PROJECT", 2)
    source = await api.create_project(world.owner, world.acme, "Source")
    root = await create_page(world.owner, source["id"], "Handbook")
    await create_page(world.owner, source["id"], "First", parent_id=root["id"])
    second = await create_page(world.owner, source["id"], "Second", parent_id=root["id"])
    merge = {"target_project_id": world.general, "confirm_name": source["name"]}

    refused = await world.owner.client.post(route(source["id"]), json=merge)
    assert refused.status_code == 409, refused.text
    assert (refused.json()["code"], refused.json()["params"]) == (
        "project.merge_too_large",
        {"limit": 2, "title": "Handbook"},
    )

    split = await world.owner.client.post(f"/pages/{second['id']}/move", json={"parent_id": None})
    assert split.is_success, split.text
    merged = await world.owner.client.post(route(source["id"]), json=merge)
    assert merged.is_success, merged.text


async def test_merge_requires_a_browser_session(world: World, api: Api) -> None:
    client, _ = await api.token(world.owner)
    params = {"target_project_id": world.general}
    preview = await client.get(f"{route(world.secret)}/preview", params=params)
    result = await client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    for response in (preview, result):
        assert response.status_code == 403
        assert response.json()["code"] == "auth.session_required"


@pytest.mark.parametrize("owner_in_audience", [True, False])
async def test_preview_respects_a_restricted_memory_audience(
    world: World, db: AsyncSession, owner_in_audience: bool
) -> None:
    await create_page(world.owner, world.secret, "Confidential", level_rank=30)
    members = [world.viewer.id, world.owner.id] if owner_in_audience else [world.viewer.id]
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), members)
    await imported(db, world.secret, "Restricted to an audience", audience_id=audience.id)
    response = await world.owner.client.get(
        f"{route(world.secret)}/preview", params={"target_project_id": world.general}
    )
    assert response.status_code == 200, response.text
    assert response.json()["counts"]["memory_items"] == int(owner_in_audience)
    assert response.json()["gained_access"] == [{"role": "viewer", "clearance_rank": 0, "count": 1}]


async def test_other_peoples_personal_connections_block_a_merge(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch)
    owner = world.owner
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    await create_page(owner, world.secret, "High", level_rank=20)
    for private in (False, True):
        connection = await connections.create_connection(
            db,
            world.admin.principal,
            uuid.UUID(world.acme),
            connector_key="fake",
            name="Personal feed",
            scope=ConnectionScope.PERSONAL,
            project_id=source_id,
            level_rank=10,
            private=private,
            secrets={"token": TOKEN, "webhook_secret": WEBHOOK_SECRET},
        )
        await db.commit()
        await connections.activate(db, world.admin.principal, connection.id)
        await db.commit()

    params = {"target_project_id": world.general}
    preview = await owner.client.get(f"{route(world.secret)}/preview", params=params)
    merge = await owner.client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    for response in (preview, merge):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "project.merge_personal_connections"
        assert response.json()["params"] == {"count": 2}
    assert (await db.get_one(Project, source_id)).trashed_at is None
    assert list(await db.scalars(select(Connection.project_id))) == [source_id, source_id]
    assert not await db.scalar(select(Page.id).where(Page.project_id == target_id))


@pytest.mark.parametrize(
    ("scope", "private", "gained"),
    [
        (ConnectionScope.SHARED, False, 1),
        (ConnectionScope.PERSONAL, False, 1),
        (ConnectionScope.PERSONAL, True, 0),
    ],
)
async def test_merge_moves_shared_and_own_connections_and_previews_their_levels(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, scope, private, gained
) -> None:
    install(monkeypatch)
    owner = world.owner
    await create_page(owner, world.secret, "High", level_rank=20)
    connection = await connections.create_connection(
        db,
        owner.principal,
        uuid.UUID(world.acme),
        connector_key="fake",
        name="Feed",
        scope=scope,
        project_id=uuid.UUID(world.secret),
        level_rank=10,
        private=private,
    )
    await db.commit()
    params = {"target_project_id": world.general}
    preview = await owner.client.get(f"{route(world.secret)}/preview", params=params)
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"]["connections"] == 1
    assert preview.json()["gained_total"] == gained
    merged = await owner.client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    assert merged.status_code == 200, merged.text
    await db.refresh(connection)
    assert connection.project_id == uuid.UUID(world.general)
    assert connection.level_rank == 10
    assert (connection.audience_id is not None) == private


async def test_preview_includes_readers_of_an_archived_channel(world: World) -> None:
    owner = world.owner
    await create_page(owner, world.secret, "High", level_rank=20)
    channel = await create_channel(owner, world.secret, "old", level_rank=10)
    url = f"/conversations/{channel['id']}"
    posted = await owner.client.post(f"{url}/messages", json={"body": "Archived content"})
    assert posted.is_success, posted.text
    assert (await owner.client.post(f"{url}/archive")).is_success
    assert (await world.editor.client.get(f"{url}/messages")).status_code == 404

    params = {"target_project_id": world.general}
    preview = await owner.client.get(f"{route(world.secret)}/preview", params=params)
    assert preview.status_code == 200, preview.text
    assert preview.json()["gained_access"] == [{"role": "editor", "clearance_rank": 10, "count": 1}]
    merged = await owner.client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    assert merged.status_code == 200, merged.text
    history = await world.editor.client.get(f"{url}/messages")
    assert history.status_code == 200, history.text
    assert "Archived content" in history.text


@pytest.mark.parametrize("kind", ["attachment", "memory_item"])
async def test_preview_includes_trashed_content(world: World, db: AsyncSession, kind: str) -> None:
    owner = world.owner
    await create_page(owner, world.secret, "High", level_rank=20)
    if kind == "attachment":
        content = Attachment(
            workspace_id=uuid.UUID(world.acme),
            project_id=uuid.UUID(world.secret),
            level_rank=10,
            file_name="notes.txt",
            content_type="text/plain",
            size_bytes=0,
            sha256="0" * 64,
            storage_key="notes",
            purpose=AttachmentPurpose.PAGE,
        )
        db.add(content)
    else:
        content = await note(db, owner, world.secret, "Old note", level_rank=10)
        content.trash_reason = TrashReason.USER
    content.trashed_at = datetime.now(UTC)
    await db.commit()

    params = {"target_project_id": world.general}
    preview = await owner.client.get(f"{route(world.secret)}/preview", params=params)
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"]["memory_items"] == 0
    assert preview.json()["gained_access"] == [{"role": "editor", "clearance_rank": 10, "count": 1}]
    merged = await owner.client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    assert merged.status_code == 200, merged.text
    await db.refresh(content)
    assert content.project_id == uuid.UUID(world.general)
    assert content.trashed_at is not None


async def test_merge_keeps_who_could_read_what_was_purged_from_the_source(
    world: World, db: AsyncSession
) -> None:
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    gone = await note(db, world.owner, world.secret, "gone", "Gone for good", level_rank=20)
    await memory.purge_item(db, gone.id)
    await db.commit()
    assert (await db.get_one(PurgedTarget, gone.id)).project_id == source_id
    merged = await world.owner.client.post(
        route(world.secret), json={"target_project_id": world.general, "confirm_name": "Secret"}
    )
    assert merged.status_code == 200, merged.text
    await db.execute(
        update(Project)
        .where(Project.id == source_id)
        .values(trashed_at=datetime.now(UTC) - trash.RETENTION)
    )
    assert await trash.purge(db, "project", source_id)
    await db.commit()
    kept = await db.get_one(PurgedTarget, gone.id, populate_existing=True)
    assert (kept.project_id, kept.level_rank) == (target_id, 20)


async def test_merge_keeps_ask_history_after_the_source_is_purged(
    world: World, db: AsyncSession
) -> None:
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    conversation = AskConversation(
        user_id=world.owner.id,
        title="History",
        workspace_id=uuid.UUID(world.acme),
        project_id=source_id,
    )
    db.add(conversation)
    await db.flush()
    turn = AskTurn(
        conversation_id=conversation.id,
        question="Where is the plan?",
        mode="answer",
        outcome="answered",
        answer="In the handbook.",
    )
    db.add(turn)
    await db.commit()
    merged = await world.owner.client.post(
        route(world.secret), json={"target_project_id": world.general, "confirm_name": "Secret"}
    )
    assert merged.status_code == 200, merged.text
    await db.execute(
        update(Project)
        .where(Project.id == source_id)
        .values(trashed_at=datetime.now(UTC) - trash.RETENTION)
    )
    assert await trash.purge(db, "project", source_id)
    await db.commit()
    await db.refresh(conversation)
    await db.refresh(turn)
    assert conversation.project_id == target_id
    assert turn.answer == "In the handbook."


async def test_merge_retargets_references_in_workspace_and_other_project_rules(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    rule = await create_rule(
        owner,
        world.acme,
        name="Workspace rule",
        project_id=None,
        trigger={"type": "manual"},
        conditions={"project_ids": [world.general, world.secret]},
        action={"type": "summarise", "min_chars": 10},
    )
    page = await create_page(owner, world.secret, "Summary")
    block = await add_block(owner, page, project_ids=[world.general, world.secret])
    merged = await owner.client.post(
        route(world.general), json={"target_project_id": world.secret, "confirm_name": "General"}
    )
    assert merged.status_code == 200, merged.text
    workspace_rule = await db.get_one(AutomationRule, uuid.UUID(rule["id"]))
    other_rule = await db.get_one(AutomationRule, uuid.UUID(block["id"]))
    assert workspace_rule.project_id is None
    assert workspace_rule.conditions["project_ids"] == [world.secret]
    # Its scope widened to all of the target: it waits for its owner to review it.
    assert workspace_rule.paused_at is not None
    assert workspace_rule.pause_code == "project_merged"
    assert other_rule.project_id == uuid.UUID(world.secret)
    assert other_rule.action["project_ids"] == [world.secret]


async def test_merge_retargets_knowledge_health_project_restrictions(
    world: World, db: AsyncSession, api: Api
) -> None:
    workspace_id = uuid.UUID(world.acme)
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    third = uuid.UUID((await api.create_project(world.owner, world.acme, "Another project"))["id"])
    entry_id = await health.log(
        db,
        world.owner.id,
        workspace_id=workspace_id,
        project_id=None,
        kind="answered_badly",
        question="How do we file an expense?",
        restrictions=health.Restrictions(project_ids=frozenset({source_id, third, target_id})),
    )
    await db.commit()
    merged = await world.owner.client.post(
        route(world.secret), json={"target_project_id": world.general, "confirm_name": "Secret"}
    )
    assert merged.status_code == 200, merged.text
    entry = await db.get_one(AskUnanswered, entry_id)
    assert entry.project_id is None
    assert len(entry.project_ids) == 2
    assert set(entry.project_ids) == {target_id, third}
    feed = await world.owner.client.get(f"/workspaces/{world.acme}/ask/unanswered")
    assert feed.status_code == 200, feed.text
    assert [item["id"] for item in feed.json()["items"]] == [str(entry_id)]


@pytest.mark.parametrize("committed", [True, False])
async def test_merge_rolls_back_if_a_background_writer_adds_content(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, committed: bool
) -> None:
    owner = world.owner
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    root = await create_page(owner, world.secret, "Content")
    publish_move = memory.publish_project_move
    connection_id = uuid.uuid4()

    async def write_during_merge(session, item_ids, project_id):
        await publish_move(session, item_ids, project_id)
        await memory.upsert_source_item(
            db,
            connection_id=connection_id,
            project_id=source_id,
            level_rank=10,
            source_type="github",
            item=SourceItem(external_id="late-item", title="Latest import", body="New content"),
        )
        if committed:
            await db.commit()

    payload = {"target_project_id": world.general, "confirm_name": "Secret"}
    with monkeypatch.context() as patch:
        patch.setattr(memory, "publish_project_move", write_during_merge)
        blocked = await asyncio.wait_for(owner.client.post(route(world.secret), json=payload), 5)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "project.merge_busy"
    await db.commit()
    assert (await db.get_one(Project, source_id)).trashed_at is None
    assert not await db.scalar(select(Page.id).where(Page.project_id == target_id))
    page = await db.get_one(Page, uuid.UUID(root["id"]))
    assert page.project_id == source_id
    item = await db.scalar(select(MemoryItem).where(MemoryItem.connection_id == connection_id))
    assert item.project_id == source_id

    merged = await owner.client.post(route(world.secret), json=payload)
    assert merged.status_code == 200, merged.text
    await db.refresh(item)
    assert item.project_id == target_id


async def test_merge_retargets_claude_code_and_deduplicates_receipts(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    database = await create_database(owner, world.secret)
    source_page = uuid.UUID(database["id"])
    target_page = uuid.UUID((await create_page(owner, world.general, "Note"))["id"])
    session_id = await db.scalar(select(UserSession.id).where(UserSession.user_id == owner.id))
    install = ClaudeCodeInstall(
        session_id=session_id,
        project_id=source_id,
        grant_hash="a" * 64,
        expires_at=datetime.now(UTC),
        scope="user",
        level_rank=10,
        hooks=["save"],
    )
    link = ClaudeCodeDatabase(
        project_id=source_id, level_rank=10, kind="diary", page_id=source_page, properties={}
    )
    target_receipt = ClaudeCodeReceipt(
        project_id=target_id, user_id=owner.id, level_rank=10, key="duplicate", page_id=target_page
    )
    duplicate = ClaudeCodeReceipt(
        project_id=source_id, user_id=owner.id, level_rank=10, key="duplicate"
    )
    unique = ClaudeCodeReceipt(
        project_id=source_id, user_id=owner.id, level_rank=10, key="unique", page_id=source_page
    )
    db.add_all([install, link, target_receipt, duplicate, unique])
    await db.commit()

    merged = await owner.client.post(
        route(world.secret), json={"target_project_id": world.general, "confirm_name": "Secret"}
    )
    assert merged.status_code == 200, merged.text
    for record in (install, link, unique):
        await db.refresh(record)
        assert record.project_id == target_id
    receipts = (await db.execute(select(ClaudeCodeReceipt.id, ClaudeCodeReceipt.page_id))).all()
    assert set(receipts) == {(target_receipt.id, target_page), (unique.id, source_page)}
    assert (await db.get_one(Page, source_page)).project_id == target_id
    assert (await db.get_one(Page, target_page)).project_id == target_id


@pytest.mark.parametrize("collision", ["database", "receipts"])
async def test_merge_refuses_conflicting_claude_code_content(
    world: World, db: AsyncSession, collision: str
) -> None:
    owner = world.owner
    source_id, target_id = uuid.UUID(world.secret), uuid.UUID(world.general)
    rows = []
    for project_id in (source_id, target_id):
        page = await create_database(owner, str(project_id))
        page_id = uuid.UUID(page["id"])
        if collision == "database":
            row = ClaudeCodeDatabase(
                project_id=project_id, level_rank=10, kind="tasks", page_id=page_id, properties={}
            )
        else:
            row = ClaudeCodeReceipt(
                project_id=project_id, user_id=owner.id, level_rank=10, key="same", page_id=page_id
            )
        rows.append(row)
    db.add_all(rows)
    await db.commit()

    params = {"target_project_id": world.general}
    preview = await owner.client.get(f"{route(world.secret)}/preview", params=params)
    merge = await owner.client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    for response in (preview, merge):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == f"project.merge_claude_{collision}"
        if collision == "database":
            assert response.json()["params"] == {"kind": "tasks", "level_rank": 10}
    assert (await db.get_one(Project, source_id)).trashed_at is None
    for row, project_id in zip(rows, (source_id, target_id), strict=True):
        await db.refresh(row)
        assert row.project_id == project_id
        assert (await db.get_one(Page, row.page_id)).project_id == project_id


async def test_only_one_concurrent_merge_creates_a_container(world: World, api: Api) -> None:
    owner = world.owner
    alternative = await api.create_project(owner, world.acme, "Alternative")
    await create_page(owner, world.secret, "Content")
    results = await asyncio.gather(
        *(
            owner.client.post(
                route(world.secret),
                json={
                    "target_project_id": target,
                    "confirm_name": "Secret",
                },
            )
            for target in (world.general, alternative["id"])
        )
    )
    assert sorted(response.status_code for response in results) == [200, 404]


async def test_merge_can_be_retried_after_a_connection_write(
    world: World, db: AsyncSession, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await connect(db, world)
    await db.execute(select(Connection.id).where(Connection.id == connection_id).with_for_update())
    payload = {"target_project_id": world.secret, "confirm_name": "General"}
    blocked = await world.owner.client.post(route(world.general), json=payload)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "project.merge_busy"
    await db.rollback()
    merged = await world.owner.client.post(route(world.general), json=payload)
    assert merged.status_code == 200, merged.text
    moved = await db.get_one(Connection, connection_id)
    assert moved.project_id == uuid.UUID(world.secret)


@pytest.mark.parametrize(
    ("refusal", "expected"),
    [
        ("same_workspace_new", "project.merge_new_workspace"),
        ("membership", "permission.role_required"),
        ("owner_required", "permission.role_required"),
        ("name", "trash.name_mismatch"),
        ("private", "page.private_move"),
    ],
)
async def test_merge_refuses_without_writing(
    world: World, api: Api, db: AsyncSession, refusal, expected
):
    source = await api.create_project(world.owner, world.acme, "Source")
    target, actor, name = world.general, world.owner, source["name"]
    root = await create_page(world.owner, source["id"], "Visible root")
    if refusal == "same_workspace_new":
        pass
    elif refusal == "membership":
        # A workspace owner is always an admin in their own projects. Use a reachable
        # destination elsewhere in which the source owner is a viewer.
        outside = (await api.create_workspace(world.outsider, "Outside"))["id"]
        await api.add(world.outsider, outside, world.owner, role="viewer")
        target = (await api.default_project(world.outsider, outside))["id"]
    elif refusal == "owner_required":
        actor = world.admin
    elif refusal == "name":
        name = name.lower()
    else:
        # The owner cannot read another person's private branch.
        await create_page(world.editor, source["id"], "Private", parent_id=root["id"], private=True)
        shown = await actor.client.get(
            f"{route(source['id'])}/preview", params={"target_project_id": target}
        )
        assert shown.status_code == 409
        assert shown.json()["code"] == expected
    destination = (
        {"target_workspace_id": world.acme}
        if refusal == "same_workspace_new"
        else {"target_project_id": target}
    )
    result = await actor.client.post(
        route(source["id"]), json={**destination, "confirm_name": name}
    )
    assert result.status_code == (403 if refusal in ("membership", "owner_required") else 409), (
        result.text
    )
    assert result.json()["code"] == expected
    assert (
        await db.scalar(
            select(func.count()).select_from(Page).where(Page.project_id == uuid.UUID(target))
        )
        == 0
    )
    assert (await db.get_one(Page, uuid.UUID(root["id"]))).project_id == uuid.UUID(source["id"])
    assert (await db.get_one(Project, uuid.UUID(source["id"]))).trashed_at is None


@pytest.mark.parametrize("as_new", [False, True])
async def test_cross_workspace_move(
    world: World, api: Api, db: AsyncSession, monkeypatch, as_new: bool
):
    owner = world.owner
    install(monkeypatch)
    level = await owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"rank": 15, "name": "Team only", "color": "#135790"},
    )
    assert level.is_success, level.text
    source = await api.create_project(
        owner,
        world.acme,
        "Field notes",
        icon="📚",
        fact_review_mode="queue",
        default_level_rank=15,
    )
    source_id = source["id"]
    root = await create_page(owner, source_id, "Sequoia notes", level_rank=15)
    board = await create_board(owner, source_id, parent_page_id=root["id"], level_rank=15)
    database = await create_database(
        owner, source_id, "Places", parent_id=root["id"], level_rank=15
    )
    related = await create_database(owner, source_id, "Tasks", level_rank=15)
    relation = await add_property(owner, related, "Place", "relation", database_id=database["id"])
    person = await add_property(owner, related, "Assigned to", "person")
    place = await create_row(owner, database, "Garden")
    task = await create_row(
        owner,
        related,
        "Dig",
        values={relation["id"]: [place["id"]], person["id"]: [str(world.viewer.id)]},
    )
    memo = await note(db, owner, source_id, "Sequoia", "Sequoia fieldwork", level_rank=15)
    connection = await connections.create_connection(
        db,
        owner.principal,
        uuid.UUID(world.acme),
        connector_key="fake",
        name="Field feed",
        scope=ConnectionScope.PERSONAL,
        project_id=uuid.UUID(source_id),
        level_rank=15,
        private=False,
        secrets={"token": TOKEN, "webhook_secret": WEBHOOK_SECRET},
    )
    revision = PageRevision(
        page_id=uuid.UUID(root["id"]),
        kind=PageRevisionKind.AUTO,
        title="Earlier notes",
        state=b"",
        page_version=0,
        level_rank=15,
    )
    db.add(revision)
    # That a person wrote in the page is known at the level it had then, as a revision is.
    contributor = PageContributor(
        page_id=uuid.UUID(root["id"]), user_id=world.viewer.id, level_rank=15
    )
    db.add(contributor)
    # Who learns which agent changed the page last follows the levels too.
    written = {"agent": "mcp", "token_id": None, "client_name": "Feed", "user_id": None}
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(root["id"]))
        .values(
            updated_by_agent={**written, "level_rank": 15},
            created_by_agent={**written, "level_rank": 15},
        )
    )
    await db.commit()
    ciphertext = connection.secrets
    # A target purged before the move is still known afterwards: where it went, at the mapped level.
    purged = PurgedTarget(id=uuid.uuid4(), project_id=uuid.UUID(source_id), level_rank=15)
    db.add(purged)
    await db.commit()
    thread = await open_thread(world.admin, root["id"])
    attachment = await owner.client.post(
        f"/projects/{source_id}/attachments",
        data={"level_rank": "15"},
        files={"file": ("notes.txt", b"Field notes")},
    )
    assert attachment.is_success, attachment.text
    attachment_id = attachment.json()["id"]
    # An imported file keeping a level of its own: its floor is mapped like any level.
    run = Import(
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(source_id),
        format=ImportFormat.NOTION,
        file_name="export.zip",
        size_bytes=1,
        sha256="0" * 64,
        level_rank=15,
        state=ImportState.DONE,
        analysis={},
    )
    db.add(run)
    await db.flush()
    db.add(
        ImportAsset(
            import_id=run.id,
            workspace_id=run.workspace_id,
            page_id=uuid.UUID(root["id"]),
            attachment_id=uuid.UUID(attachment_id),
            level_floor=15,
        )
    )
    await db.commit()
    channel = await create_channel(owner, source_id, "fieldwork", level_rank=15)
    await post(owner, channel, "Sequoia fieldwork")
    rule = await create_rule(
        world.admin,
        world.acme,
        name="Move with the project",
        project_id=source_id,
        trigger={"type": "manual"},
        conditions={"project_ids": [source_id]},
        action={"type": "summarise"},
    )
    external_rule = await create_rule(
        owner,
        world.acme,
        name="Filter on the project",
        trigger={"type": "manual"},
        conditions={"project_ids": [source_id, world.general]},
        action={"type": "summarise"},
    )
    reader = await api.join(owner, world.acme, "source@example.com", clearance_rank=20)
    assert (await reader.client.get(f"/pages/{root['id']}")).is_success
    assert (await reader.client.get(f"/conversations/{channel['id']}/messages")).is_success
    for actor in (owner, reader):
        favourite = await actor.client.post(
            f"/workspaces/{world.acme}/favourites", json={"kind": "page", "target_id": root["id"]}
        )
        assert favourite.is_success, favourite.text
    params = (
        {"target_workspace_id": world.other}
        if as_new
        else {"target_project_id": world.other_general}
    )
    response = await owner.client.get(f"{route(source_id)}/preview", params=params)
    assert response.is_success, response.text
    preview = response.json()
    assert preview["blockers"] == []
    assert preview["gained_total"] >= 1
    assert preview["people_not_in_destination_count"] == 2
    assert {person["user_id"] for person in preview["people_not_in_destination"]} == {
        str(world.viewer.id),
        str(world.admin.id),
    }
    assert (
        next(row for row in preview["level_mapping"] if row["source_rank"] == 15)["target_rank"]
        == 20
    )
    response = await owner.client.post(
        route(source_id), json={**params, "confirm_name": "Field notes"}
    )
    assert response.is_success, response.text
    result = response.json()
    project_id = result["target_project_id"]
    if as_new:
        assert result["container_page_id"] is None
        project = (await world.outsider.client.get(f"/projects/{project_id}")).json()
        assert [
            project[key]
            for key in ("name", "icon", "visibility", "fact_review_mode", "default_level_rank")
        ] == ["Field notes", "📚", "workspace", "queue", 20]
    else:
        assert project_id == world.other_general
        container = await world.outsider.client.get(f"/pages/{result['container_page_id']}")
        assert container.json()["title"] == "Field notes"
    opened = (await world.outsider.client.get(f"/pages/{root['id']}")).json()
    assert opened["project_id"] == project_id
    assert opened["parent_id"] == result["container_page_id"]
    assert opened["level_rank"] == 20
    moved_board = await db.get_one(Whiteboard, uuid.UUID(board["id"]))
    assert moved_board.workspace_id == uuid.UUID(world.other)
    assert moved_board.parent_page_id == uuid.UUID(root["id"])
    assert moved_board.level_rank == 20
    assert (
        await db.scalar(
            select(Whiteboard.updated_level_rank).where(Whiteboard.id == moved_board.id)
        )
        == 20
    )
    assert (
        await db.scalar(select(Page.updated_level_rank).where(Page.id == uuid.UUID(root["id"])))
        == 20
    )
    row = await get_row(world.outsider, task)
    assert row["values"][relation["id"]][0]["title"] == "Garden"
    for path in (
        f"/conversations/{channel['id']}/messages",
        f"/pages/{root['id']}",
        f"/whiteboards/{board['id']}",
        f"/attachments/{attachment_id}",
        f"/comment-threads/{thread['thread']['id']}/comments",
    ):
        assert (await world.outsider.client.get(path)).is_success
        assert (await reader.client.get(path)).status_code == 404
    await db.refresh(connection)
    assert connection.workspace_id == uuid.UUID(world.other)
    assert connection.project_id == uuid.UUID(project_id)
    assert connection.level_rank == 20
    assert connection.secrets == ciphertext
    await db.refresh(revision)
    assert revision.level_rank == 20
    await db.refresh(contributor)
    assert contributor.level_rank == 20
    await db.refresh(purged)
    assert (purged.project_id, purged.level_rank) == (uuid.UUID(project_id), 20)
    assert await db.scalar(
        select(Page.updated_by_agent).where(Page.id == uuid.UUID(root["id"]))
    ) == {**written, "level_rank": 20}
    assert await db.scalar(
        select(Page.created_by_agent).where(Page.id == uuid.UUID(root["id"]))
    ) == {**written, "level_rank": 20}
    asset = await db.scalar(
        select(ImportAsset)
        .where(ImportAsset.attachment_id == uuid.UUID(attachment_id))
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    assert (asset.workspace_id, asset.level_floor) == (uuid.UUID(world.other), 20)
    discussion = await db.get_one(CommentThread, uuid.UUID(thread["thread"]["id"]))
    assert discussion.workspace_id == uuid.UUID(world.other)
    favourites = (
        await db.execute(
            select(Favourite.user_id, Favourite.workspace_id).where(
                Favourite.page_id == uuid.UUID(root["id"])
            )
        )
    ).all()
    assert favourites == [(owner.id, uuid.UUID(world.other))]
    assert (await db.get_one(Project, uuid.UUID(source_id))).trashed_at is not None
    for item, workspace_id, filters in (
        (rule, world.other, [project_id]),
        (external_rule, world.acme, [world.general]),
    ):
        row = await db.get_one(AutomationRule, uuid.UUID(item["id"]))
        assert row.workspace_id == uuid.UUID(workspace_id)
        assert row.conditions["project_ids"] == filters
        assert row.paused_at is not None
    for actor, found in ((world.outsider, True), (reader, False)):
        search = await actor.client.get("/search", params={"q": "Sequoia"})
        assert search.is_success, search.text
        assert (str(memo.id) in search.text) == found


async def test_cross_workspace_move_maps_a_floor_only_an_imported_file_keeps(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    level = await owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"rank": 15, "name": "Team only", "color": "#135790"},
    )
    assert level.is_success, level.text
    source = await owner.client.post(
        f"/workspaces/{world.acme}/projects", json={"name": "Archive", "default_level_rank": 30}
    )
    assert source.is_success, source.text
    source_id = source.json()["id"]
    root = await create_page(owner, source_id, "Archive notes", level_rank=30)
    attachment = await owner.client.post(
        f"/projects/{source_id}/attachments",
        data={"level_rank": "30"},
        files={"file": ("notes.txt", b"Archive notes")},
    )
    assert attachment.is_success, attachment.text
    attachment_id = uuid.UUID(attachment.json()["id"])
    # The file rose above the level it was imported at: nothing else uses that level.
    run = Import(
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(source_id),
        format=ImportFormat.NOTION,
        file_name="export.zip",
        size_bytes=1,
        sha256="0" * 64,
        level_rank=30,
        state=ImportState.DONE,
        analysis={},
    )
    db.add(run)
    await db.flush()
    db.add(
        ImportAsset(
            import_id=run.id,
            workspace_id=run.workspace_id,
            page_id=uuid.UUID(root["id"]),
            attachment_id=attachment_id,
            level_floor=15,
        )
    )
    await db.commit()

    params = {"target_workspace_id": world.other}
    preview = await owner.client.get(f"{route(source_id)}/preview", params=params)
    assert preview.is_success, preview.text
    assert preview.json()["blockers"] == []
    moved = await owner.client.post(route(source_id), json={**params, "confirm_name": "Archive"})
    assert moved.is_success, moved.text
    asset = await db.scalar(
        select(ImportAsset)
        .where(ImportAsset.attachment_id == attachment_id)
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    assert (asset.workspace_id, asset.level_floor) == (uuid.UUID(world.other), 20)


async def test_cross_workspace_move_deduplicates_receipts_at_the_mapped_level(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    level = await owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"rank": 15, "name": "Team only", "color": "#135790"},
    )
    assert level.is_success, level.text
    target_page = await create_page(owner, world.other_general, "Existing", level_rank=20)
    destination = ClaudeCodeReceipt(
        project_id=uuid.UUID(world.other_general),
        user_id=owner.id,
        level_rank=20,
        key="duplicate",
        page_id=uuid.UUID(target_page["id"]),
    )
    db.add_all(
        [
            destination,
            ClaudeCodeReceipt(
                project_id=uuid.UUID(world.general),
                user_id=owner.id,
                level_rank=15,
                key="duplicate",
            ),
        ]
    )
    await db.commit()

    params = {"target_project_id": world.other_general}
    preview = await owner.client.get(f"{route(world.general)}/preview", params=params)
    assert preview.is_success, preview.text
    assert preview.json()["blockers"] == []
    moved = await owner.client.post(
        route(world.general), json={**params, "confirm_name": "General"}
    )
    assert moved.is_success, moved.text
    assert list(await db.scalars(select(ClaudeCodeReceipt.id))) == [destination.id]


async def test_cross_workspace_move_keeps_automation_history_and_retry(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    created = await create_rule(
        owner,
        world.acme,
        name="Project rule",
        project_id=world.general,
        trigger={"type": "memory_item"},
        action={"type": "notify", "user_ids": [str(owner.id)]},
    )
    rule_id = uuid.UUID(created["id"])
    item = await note(db, owner, world.general, "Field notes", "Findings")
    run = AutomationRun(
        rule_id=rule_id,
        workspace_id=uuid.UUID(world.acme),
        trigger="memory_item",
        dedupe_key=f"item:{item.id}:{item.content_hash}",
        status=RunStatus.FAILED,
        target_type="memory_item",
        target_id=item.id,
        input_ids=[item.id],
    )
    db.add(run)
    await db.commit()

    response = await owner.client.post(
        route(world.general),
        json={"target_project_id": world.other_general, "confirm_name": "General"},
    )
    assert response.is_success, response.text
    history = await owner.client.get(f"/automation-rules/{rule_id}/runs")
    assert history.is_success, history.text
    assert [(entry["id"], entry["status"]) for entry in history.json()["items"]] == [
        (str(run.id), "failed")
    ]
    overview = await owner.client.get(f"/workspaces/{world.other}/automation-overview")
    assert overview.is_success, overview.text
    [stats] = [entry for entry in overview.json()["rules"] if entry["id"] == str(rule_id)]
    assert (stats["runs_24h"], stats["failures_24h"], stats["last_status"]) == (1, 1, "failed")

    rule = await db.get_one(AutomationRule, rule_id)
    retried = await automation_engine._claim(
        db,
        rule,
        trigger=run.trigger,
        dedupe_key=run.dedupe_key,
        target_type=run.target_type,
        target_id=run.target_id,
    )
    assert retried is not None
    assert retried.id == run.id
    assert retried.workspace_id == uuid.UUID(world.other)
    assert (retried.status, retried.attempts) == (RunStatus.RUNNING, 2)


async def test_cross_workspace_move_pauses_rules_that_point_to_moved_content(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch)
    owner = world.owner
    page = await create_page(owner, world.general, "Digest")
    channel = await create_channel(owner, world.general, "digest", level_rank=10)
    connection = await connections.create_connection(
        db,
        owner.principal,
        uuid.UUID(world.acme),
        connector_key="fake",
        name="Notes",
        scope=ConnectionScope.SHARED,
        project_id=uuid.UUID(world.general),
        level_rank=10,
        private=False,
        secrets={"token": TOKEN, "webhook_secret": WEBHOOK_SECRET},
    )
    await db.commit()
    rules = []
    for trigger, action in (
        ("manual", {"type": "digest", "page_id": page["id"]}),
        ("memory_item", {"type": "notify", "conversation_id": channel["id"]}),
        (
            "memory_item",
            {
                "type": "connection_action",
                "connection_id": str(connection.id),
                "action": "create_note",
                "inputs": {"title": "{{item.title}}"},
            },
        ),
    ):
        rule = await create_rule(
            owner, world.acme, name=action["type"], trigger={"type": trigger}, action=action
        )
        rules.append(rule)

    response = await owner.client.post(
        route(world.general), json={"target_workspace_id": world.other, "confirm_name": "General"}
    )
    assert response.is_success, response.text
    for created in rules:
        rule = await db.get_one(AutomationRule, uuid.UUID(created["id"]))
        assert rule.workspace_id == uuid.UUID(world.acme)
        assert rule.project_id is None
        assert rule.action == created["action"]
        assert rule.paused_at is not None
        assert rule.pause_code == automation_engine.PAUSE_PROJECT_WORKSPACE_MOVED
        assert "action points to content that moved" in rule.pause_reason


@pytest.mark.parametrize("kind", ["thread", "attachment"])
async def test_cross_workspace_move_serializes_concurrent_child_creation(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    owner = world.owner
    if kind == "thread":
        target = await create_page(owner, world.general, "Notes")
        create = owner.client.post(
            "/comment-threads",
            json={
                "target_type": "page",
                "target_id": target["id"],
                "body": comment_text("Question"),
            },
        )
    else:
        target = await create_channel(owner, world.general, "notes", level_rank=10)
        create = owner.client.post(
            f"/conversations/{target['id']}/attachments", files={"file": ("notes.txt", b"Notes")}
        )
    content_moved = asyncio.Event()
    finish_move = asyncio.Event()
    move_content = project_transfer.move_content

    async def hold_move(*args):
        moved = await move_content(*args)
        content_moved.set()
        await finish_move.wait()
        return moved

    monkeypatch.setattr(project_transfer, "move_content", hold_move)
    move = asyncio.create_task(
        owner.client.post(
            route(world.general),
            json={"target_workspace_id": world.other, "confirm_name": "General"},
        )
    )
    writing = None
    try:
        await asyncio.wait_for(content_moved.wait(), 5)
        writing = asyncio.create_task(create)
        await wait_until_blocked(writing)
        assert not writing.done()
    finally:
        finish_move.set()
        moved = await move
        if writing is not None:
            response = await writing
        else:
            create.close()
    assert moved.is_success, moved.text
    assert response.status_code == 201, response.text
    if kind == "thread":
        child = await db.get_one(CommentThread, uuid.UUID(response.json()["thread"]["id"]))
    else:
        child = await db.get_one(Attachment, uuid.UUID(response.json()["id"]))
    assert child.workspace_id == uuid.UUID(world.other)


@pytest.mark.parametrize(
    "blocker",
    ["level", "private_audience", "relations", "incoming_relation", "connections", "channels"],
)
async def test_cross_workspace_blockers(
    world: World, api: Api, db: AsyncSession, monkeypatch, blocker
):
    owner = world.owner
    source = await api.create_project(owner, world.acme, "Moving project")
    source_id = source["id"]
    if blocker == "level":
        level = await owner.client.post(
            f"/workspaces/{world.acme}/levels",
            json={"rank": 45, "name": "Sensitive", "color": "#135790"},
        )
        assert level.is_success, level.text
        await create_page(owner, source_id, "High page", level_rank=45)
    elif blocker == "private_audience":
        await create_page(owner, source_id, "Private", private=True)
    elif blocker in {"relations", "incoming_relation"}:
        inside = await create_database(owner, source_id, "Inside")
        outside = await create_database(owner, world.general, "Outside")
        left, right = (inside, outside) if blocker == "relations" else (outside, inside)
        relation = await add_property(owner, left, "Relation", "relation", database_id=right["id"])
    elif blocker == "connections":
        install(monkeypatch)
        await connections.create_connection(
            db,
            world.admin.principal,
            uuid.UUID(world.acme),
            connector_key="fake",
            name="Source only",
            scope=ConnectionScope.PERSONAL,
            project_id=uuid.UUID(source_id),
            level_rank=10,
            private=False,
            config={},
            secrets={},
        )
        await db.commit()
    else:
        channel = await create_channel(owner, source_id, "source-only", level_rank=0)
        response = await add_member(owner, channel, world.viewer)
        assert response.is_success, response.text
    params = {"target_workspace_id": world.other}
    preview = await owner.client.get(f"{route(source_id)}/preview", params=params)
    assert preview.is_success, preview.text
    code = "relations" if blocker == "incoming_relation" else blocker
    matching = [row for row in preview.json()["blockers"] if row["code"] == code]
    assert matching, preview.json()
    if blocker == "level":
        assert matching[0]["names"] == ["Sensitive"]
        assert matching[0]["count"] >= 1
    if code == "relations":
        assert matching[0]["names"] == ["Inside", "Outside"]
    if blocker == "channels":
        assert matching[0]["names"] == ["source-only"]
    result = await owner.client.post(
        route(source_id), json={**params, "confirm_name": source["name"]}
    )
    assert result.status_code == 409, result.text
    assert result.json()["params"]["blockers"] == preview.json()["blockers"]
    assert (await db.get_one(Project, uuid.UUID(source_id))).trashed_at is None
    if code == "relations":
        property_path = f"/databases/{left['id']}/properties/{relation['id']}"
        deleted = await owner.client.delete(property_path)
        assert deleted.is_success, deleted.text
        moved = await owner.client.post(
            route(source_id), json={**params, "confirm_name": source["name"]}
        )
        assert moved.is_success, moved.text
        restored = await owner.client.post(f"{property_path}/restore")
        assert restored.status_code == 422, restored.text


@pytest.mark.parametrize("as_new", [False, True])
async def test_cross_workspace_move_requires_source_owner_and_destination_admin(
    world: World, api: Api, as_new: bool
) -> None:
    destination = (await api.create_workspace(world.admin, "Destination"))["id"]
    target = (await api.default_project(world.admin, destination))["id"]
    await api.add(world.admin, destination, world.owner, role="viewer", clearance_rank=30)
    params = {"target_workspace_id": destination} if as_new else {"target_project_id": target}
    for actor, role in ((world.admin, "owner"), (world.owner, "admin")):
        preview = await actor.client.get(f"{route(world.general)}/preview", params=params)
        move = await actor.client.post(
            route(world.general), json={**params, "confirm_name": "General"}
        )
        for result in (preview, move):
            assert result.status_code == 403, result.text
            assert result.json()["params"] == {"role": role}

    changed = await world.admin.client.patch(
        f"/workspaces/{destination}/members/{world.owner.id}", json={"role": "admin"}
    )
    assert changed.is_success, changed.text
    preview = await world.owner.client.get(f"{route(world.general)}/preview", params=params)
    assert preview.is_success, preview.text
    moved = await world.owner.client.post(
        route(world.general), json={**params, "confirm_name": "General"}
    )
    assert moved.is_success, moved.text


async def test_cross_workspace_move_rechecks_open_rooms(
    world: World,
    api: Api,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create_page(world.owner, world.general, "Shared notes")
    board = await create_board(world.owner, world.general, parent_page_id=page["id"])
    server = Server()
    await server.start()
    try:
        page_room = await Collaborator.join(server, world.admin, page)
        server.url = server.url.replace("/realtime/pages", "/realtime/whiteboards")
        board_room = await Collaborator.join(server, world.admin, board)
        await asyncio.wait_for(page_room.synced.wait(), 5)
        await asyncio.wait_for(board_room.synced.wait(), 5)
        moved = await world.owner.client.post(
            route(world.general),
            json={"target_project_id": world.other_general, "confirm_name": "General"},
        )
        assert moved.is_success, moved.text
        assert await page_room.closed() == 4403
        assert await board_room.closed() == 4403
        assert (await api.default_project(world.owner, world.acme))["id"] != world.general
        change_workspaces = set(
            await db.scalars(
                select(RealtimeEvent.workspace_id).where(RealtimeEvent.type == "tenancy.changed")
            )
        )
        assert {uuid.UUID(world.acme), uuid.UUID(world.other)} <= change_workspaces
    finally:
        await server.stop()
        await realtime.rooms.shutdown()
        await board_rooms.shutdown()
