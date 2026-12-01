import uuid

import pytest
from sqlalchemy import select

from syna.audiences.service import create_audience
from syna.audit.models import AuditEvent
from syna.memory.models import FactEvidence, MemoryItem

from .test_memory_api import extracted, get, imported, note


async def move(actor, source, target, **selection):
    return await actor.client.post(
        f"/projects/{source}/memory/items/move", json={"target_project_id": target, **selection}
    )


async def test_move_parent_keeps_descendants_evidence_and_history(db, world):
    root = await imported(db, world.general, "root")
    child = await imported(db, world.general, "child", parent_external_id="root")
    leaf = await imported(db, world.general, "leaf", parent_external_id="child")
    fact = await extracted(db, "Fact based on two sources", root, leaf)
    before = await get(world.owner, leaf.id)
    response = await move(world.owner, world.general, world.secret, item_ids=[str(root.id)])
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 4}
    for item in (root, child, leaf, fact):
        assert (await get(world.owner, item.id))["project_id"] == world.secret
    after = await get(world.owner, leaf.id)
    for field in ("parent_id", "external_id", "updated_at", "provenance", "connection_id"):
        assert after[field] == before[field]
    edges = list(await db.scalars(select(FactEvidence).where(FactEvidence.fact_id == fact.id)))
    assert {(edge.source_id, str(edge.project_id)) for edge in edges} == {
        (root.id, world.secret),
        (leaf.id, world.secret),
    }
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "project.moved_imported_items",
            AuditEvent.target_id == world.general,
        )
    )
    assert event.actor_user_id == world.owner.id
    assert event.details["target_project_id"] == world.secret
    assert event.details["moved"] == 4
    assert set(event.details["item_ids"]) == {str(item.id) for item in (root, child, leaf, fact)}


async def test_partial_tree_and_split_evidence_are_atomic(db, world):
    root = await imported(db, world.general, "root")
    child = await imported(db, world.general, "child", parent_external_id="root")
    other = await imported(db, world.general, "other")
    await extracted(db, "Both needed", child, other)
    for item, code in ((child, "memory.move_parent"), (root, "memory.move_evidence")):
        response = await move(world.owner, world.general, world.secret, item_ids=[str(item.id)])
        assert response.status_code == 409, response.text
        assert response.json()["code"] == code
    for item in (root, child, other):
        assert (await get(world.owner, item.id))["project_id"] == world.general


@pytest.mark.parametrize("by_connection", [True, False])
async def test_bulk_selection_is_project_scoped(db, world, by_connection):
    root = await imported(db, world.general, "one", level_rank=0)
    second = await imported(db, world.general, "two")
    elsewhere = await imported(db, world.secret, "elsewhere")
    manual = await note(world.owner, world.general, "Manual")
    selector = (
        {"connection_id": str(root.connection_id)}
        if by_connection
        else {"filters": {"source_type": "github", "level_rank": 0}}
    )
    response = await move(world.owner, world.general, world.secret, **selector)
    assert response.status_code == 200, response.text
    assert response.json()["moved"] == (2 if by_connection else 1)
    assert (await get(world.owner, root.id))["project_id"] == world.secret
    assert (await get(world.owner, second.id))["project_id"] == (
        world.secret if by_connection else world.general
    )
    assert (await get(world.owner, elsewhere.id))["project_id"] == world.secret
    assert (await get(world.owner, manual["id"]))["project_id"] == world.general


async def test_move_requires_both_roles_and_every_descendant(db, world, api):
    target = (await api.create_project(world.owner, world.acme, "Target"))["id"]
    root = await imported(db, world.general, "root")
    child = await imported(
        db, world.general, "secret-reply", level_rank=30, parent_external_id="root"
    )
    for actor, destination in (
        (world.viewer, target),
        (world.editor, world.other_general),
        (world.editor, target),
    ):
        response = await move(actor, world.general, destination, item_ids=[str(root.id)])
        assert response.status_code == 403, response.text
        assert str(child.id) not in response.text
    assert (await get(world.owner, root.id))["project_id"] == world.general


async def test_audience_and_invalid_selections(db, world):
    root = await imported(db, world.general, "private")
    audience = await create_audience(db, uuid.UUID(world.acme), [world.owner.id])
    root.audience_id = audience.id
    await db.commit()
    assert (await move(world.owner, world.general, world.secret, filters={})).json()[
        "code"
    ] == "memory.move_private"
    for selection in (
        {},
        {"item_ids": []},
        {"filters": {}, "item_ids": [str(root.id)]},
        {"filters": {"project_id": world.secret}},
        {"filters": {"limt": 1}},
        {"filters": {"q": "private"}},
    ):
        assert (
            await move(world.owner, world.general, world.secret, **selection)
        ).status_code == 422


async def test_moves_stay_in_the_workspace_and_need_a_browser_session(db, world, api):
    root = await imported(db, world.general, "root")
    response = await move(world.owner, world.general, world.other_general, item_ids=[str(root.id)])
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "memory.move_workspace"
    client, _ = await api.token(world.owner)
    response = await client.post(
        f"/projects/{world.general}/memory/items/move",
        json={"target_project_id": world.secret, "item_ids": [str(root.id)]},
    )
    assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")
    assert (await get(world.owner, root.id))["project_id"] == world.general


async def test_an_unresolved_external_parent_does_not_block_a_move(db, world):
    orphan = await imported(db, world.general, "file", parent_external_id="repo-never-imported")
    child = await imported(db, world.general, "reply", parent_external_id="file")
    response = await move(world.owner, world.general, world.secret, item_ids=[str(orphan.id)])
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 2}
    for item in (orphan, child):
        assert (await get(world.owner, item.id))["project_id"] == world.secret
    await db.refresh(orphan)
    assert orphan.parent_external_id == "repo-never-imported"


async def test_settings_moves_a_connections_imports_across_prior_projects(
    db, world, api, monkeypatch
):
    from .connection_fakes import install
    from .test_connections_api import create

    install(monkeypatch)
    destination = (await api.create_project(world.owner, world.acme, "Destination"))["id"]
    connection = await create(world.owner, world.acme, project_id=world.general)
    first = await imported(db, world.secret, "previous destination")
    second = await imported(db, world.general, "current destination")
    unrelated = await imported(db, world.general, "another connection")
    first.connection_id = second.connection_id = uuid.UUID(connection["id"])
    await db.commit()
    url = f"/connections/{connection['id']}/memory/items/move"
    target = {"target_project_id": destination}
    assert (await world.editor.client.post(url, json=target)).status_code == 403
    response = await world.owner.client.post(url, json=target)
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 2}
    assert (await world.owner.client.post(url, json=target)).json() == {"moved": 0}
    assert (await get(world.owner, unrelated.id))["project_id"] == world.general
    for item in (first, second):
        assert (await get(world.owner, item.id))["project_id"] == destination
    assert (await world.owner.client.get(f"/connections/{connection['id']}")).json()[
        "project_id"
    ] == world.general


async def test_filters_move_only_the_matching_imports(db, world):
    matching = await imported(db, world.general, "parsley", labels=["kitchen"])
    other = await imported(db, world.general, "parsley seeds")
    await note(world.owner, world.general, "parsley by hand", labels=["kitchen"])
    response = await move(world.owner, world.general, world.secret, filters={"label": "kitchen"})
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 1}
    assert (await get(world.owner, matching.id))["project_id"] == world.secret
    assert (await get(world.owner, other.id))["project_id"] == world.general


async def test_explicit_ids_must_be_readable_imports_in_the_source(db, world, api):
    target = (await api.create_project(world.owner, world.acme, "Target"))["id"]
    visible = await imported(db, world.general, "visible")
    hidden = await imported(db, world.general, "hidden", level_rank=30)
    elsewhere = await imported(db, world.secret, "elsewhere")
    manual = await note(world.owner, world.general, "Manual", level_rank=0)
    ingested = await world.owner.client.post(
        "/ingest",
        json={
            "project_id": world.general,
            "external_id": "issue-1",
            "title": "Issue",
            "body": "Body",
        },
    )
    assert ingested.is_success, ingested.text
    ingested_id = ingested.json()["item"]["id"]
    for invalid in (hidden.id, elsewhere.id, manual["id"], ingested_id, uuid.uuid4()):
        response = await move(
            world.editor, world.general, target, item_ids=[str(visible.id), str(invalid)]
        )
        assert response.status_code == 404, response.text
        assert str(invalid) not in response.text
    assert (await get(world.owner, visible.id))["project_id"] == world.general


async def test_move_respects_fact_and_destination_clearances(db, world, api):
    target = (await api.create_project(world.owner, world.acme, "Target"))["id"]
    root = await imported(db, world.general, "visible")
    hidden_fact = await extracted(db, "Restricted", root, level_rank=20)
    response = await move(world.editor, world.general, target, item_ids=[str(root.id)])
    assert response.status_code == 403
    assert str(hidden_fact.id) not in response.text


async def test_saved_content_keeps_its_sources_in_place(db, world):
    from syna.pages.models import ContentDependency

    source = await imported(db, world.general, "issue-1", body="Body")
    saved = await note(world.owner, world.general, "Saved answer")
    db.add(
        ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_id=uuid.UUID(saved["id"]),
            target_kind="memory_item",
            source_ids=[source.id],
        )
    )
    await db.commit()
    response = await move(world.owner, world.general, world.secret, item_ids=[str(source.id)])
    assert response.status_code == 409
    assert response.json()["code"] == "memory.move_dependency"
    assert (await get(world.owner, source.id))["project_id"] == world.general


async def test_sync_after_move_keeps_destination_and_uses_its_restricted_level(
    db, world, monkeypatch
):
    from .connection_fakes import Scenario, install, item, items_of
    from .test_connections_engine import connect, sync

    scenario = install(monkeypatch, Scenario(pages=[[item(1, restricted=True), item(2)]]))
    connection = await connect(db, world)
    await sync(connection)
    before = await items_of(db, connection)
    ids = {key: value.id for key, value in before.items()}
    await db.commit()
    assert (
        await world.owner.client.post(
            f"/workspaces/{world.acme}/levels",
            json={
                "rank": 50,
                "name": "Destination restricted",
                "color": "#135790",
            },
        )
    ).is_success
    response = await move(world.owner, world.general, world.secret, connection_id=str(connection))
    assert response.is_success, response.text
    assert (await get(world.owner, ids["1"]))["level_rank"] == 50
    scenario.pages.append([item(2, restricted=True), item(3)])
    await sync(connection)
    after = await items_of(db, connection)
    for key in ("1", "2"):
        assert (after[key].id, after[key].level_rank, str(after[key].project_id)) == (
            ids[key],
            50,
            world.secret,
        )
    assert str(after["3"].project_id) == world.general


async def test_matching_selection_extends_beyond_the_loaded_page(db, world):
    for index in range(51):
        await imported(db, world.general, f"bulk-{index}")
    page = await world.owner.client.get("/memory/items", params={"project_id": world.general})
    assert len(page.json()["items"]) == 50
    assert page.json()["next_cursor"]
    response = await move(
        world.owner, world.general, world.secret, filters={"source_type": "github"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 51}


async def test_a_purge_needs_every_project_holding_the_imports(db, world, monkeypatch):
    from .connection_fakes import install
    from .test_connections_api import create

    install(monkeypatch)
    connection = await create(world.editor, world.acme, project_id=world.general, scope="personal")
    item = await imported(db, world.general, "moved later")
    item.connection_id = uuid.UUID(connection["id"])
    await db.commit()
    response = await move(world.owner, world.general, world.secret, item_ids=[str(item.id)])
    assert response.status_code == 200, response.text
    url = f"/connections/{connection['id']}"
    refused = await world.editor.client.delete(url, params={"items": "purge"})
    assert (refused.status_code, refused.json()["code"]) == (403, "connection.purge_needs_access")
    assert (await get(world.owner, item.id))["project_id"] == world.secret

    back = await move(world.owner, world.secret, world.general, item_ids=[str(item.id)])
    assert back.status_code == 200, back.text
    assert (await world.editor.client.delete(url, params={"items": "purge"})).status_code == 204
    # Once a purge is asked for, what it will delete no longer moves.
    response = await move(world.owner, world.general, world.secret, item_ids=[str(item.id)])
    assert (response.status_code, response.json()["code"]) == (409, "memory.move_removing")


async def test_a_move_links_what_waits_for_a_parent_in_the_destination(db, world):
    parent = await imported(db, world.general, "thread")
    assert (
        await move(world.owner, world.general, world.secret, item_ids=[str(parent.id)])
    ).is_success
    # Imported after its parent moved: nothing in its project to link to.
    late = await imported(db, world.general, "late reply", parent_external_id="thread")
    waiting = await imported(db, world.secret, "early reply", parent_external_id="question")
    question = await imported(db, world.general, "question")
    for item in (late, question):
        response = await move(world.owner, world.general, world.secret, item_ids=[str(item.id)])
        assert response.status_code == 200, response.text
    for child, expected in ((late, parent), (waiting, question)):
        await db.refresh(child)
        assert child.parent_id == expected.id


async def test_a_move_waits_for_a_purge_asked_meanwhile(db, world, monkeypatch):
    import asyncio

    from sqlalchemy import text

    from syna.db import SessionLocal

    from .connection_fakes import install
    from .test_connections_api import create

    install(monkeypatch)
    connection = await create(world.owner, world.acme, project_id=world.general)
    item = await imported(db, world.general, "racing")
    item.connection_id = uuid.UUID(connection["id"])
    await db.commit()
    async with SessionLocal() as purge:
        # A removal in progress holds the connection, as deleting it does.
        await purge.execute(
            text("SELECT 1 FROM connections WHERE id = :id FOR NO KEY UPDATE"),
            {"id": connection["id"]},
        )
        moving = asyncio.create_task(
            move(world.owner, world.general, world.secret, item_ids=[str(item.id)])
        )
        await asyncio.sleep(0.5)
        assert not moving.done()
        await purge.execute(
            text("UPDATE connections SET remove_requested_at = now() WHERE id = :id"),
            {"id": connection["id"]},
        )
        await purge.commit()
    response = await moving
    assert (response.status_code, response.json()["code"]) == (409, "memory.move_removing")
    assert (await get(world.owner, item.id))["project_id"] == world.general


async def test_settings_refuse_a_destination_in_another_workspace(world, monkeypatch):
    from syna.main import app

    from .connection_fakes import install
    from .test_connections_api import create

    install(monkeypatch)
    connection = await create(world.owner, world.acme, project_id=world.general)
    response = await world.owner.client.post(
        f"/connections/{connection['id']}/memory/items/move",
        json={"target_project_id": world.other_general},
    )
    assert (response.status_code, response.json()["code"]) == (422, "memory.move_workspace")
    paths = app.openapi()["paths"]
    for path in (
        "/api/v1/projects/{project_id}/memory/items/move",
        "/api/v1/connections/{connection_id}/memory/items/move",
    ):
        assert paths[path]["post"]["security"] == [{"APIKeyCookie": []}]


async def test_a_restriction_uses_the_top_level_of_the_moment(db, world, monkeypatch):
    from syna_connector_sdk import ItemUpsert

    from syna.connections import engine
    from syna.connections.models import Connection

    from .connection_fakes import install, item
    from .test_connections_engine import connect

    install(monkeypatch)
    connection = await db.get(Connection, await connect(db, world))
    # The import began when the top level was 30; one above was added since.
    writer = engine.Writer(connection, 30, connection.created_at)
    added = await world.owner.client.post(
        f"/workspaces/{world.acme}/levels",
        json={"rank": 50, "name": "Above", "color": "#135790"},
    )
    assert added.is_success
    await writer.apply(db, ItemUpsert(item=item(1, restricted=True)))
    await db.commit()
    stored = await db.scalar(
        select(MemoryItem).where(
            MemoryItem.connection_id == connection.id, MemoryItem.external_id == "1"
        )
    )
    assert stored.level_rank == 50


async def test_a_move_raises_the_items_to_the_level_asked_and_never_lowers_one(db, world):
    low = await imported(db, world.general, "low", level_rank=10)
    child = await imported(db, world.general, "child", level_rank=10, parent_external_id="low")
    high = await imported(db, world.general, "high", level_rank=20)

    missing = await move(
        world.owner, world.general, world.secret, item_ids=[str(low.id)], level_rank=15
    )
    assert missing.status_code == 422, missing.text
    assert missing.json()["code"] == "level.not_found"
    for item in (low, high):
        response = await move(
            world.owner, world.general, world.secret, item_ids=[str(item.id)], level_rank=20
        )
        assert response.status_code == 200, response.text
    for item in (low, child, high):
        assert (await get(world.owner, item.id))["level_rank"] == 20
    event = await db.scalar(
        select(AuditEvent)
        .where(AuditEvent.action == "project.moved_imported_items")
        .order_by(AuditEvent.created_at)
        .limit(1)
    )
    assert event.details["level_rank"] == 20


async def test_a_move_never_raises_above_the_clearance_of_the_mover(db, world):
    item = await imported(db, world.general, "one", level_rank=10)

    response = await move(
        world.admin, world.general, world.secret, item_ids=[str(item.id)], level_rank=30
    )

    assert response.status_code in (403, 404), response.text
    assert (await get(world.owner, item.id))["level_rank"] == 10
