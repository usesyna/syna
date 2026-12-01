import uuid

import pytest
from sqlalchemy import select

from syna.audiences.service import create_audience
from syna.audit.models import AuditEvent
from syna.memory.models import FactEvidence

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
    response = await move(world.owner, world.general, world.other_general, **selector)
    assert response.status_code == 200, response.text
    assert response.json()["moved"] == (2 if by_connection else 1)
    assert (await get(world.owner, root.id))["workspace_id"] == world.other
    assert (await get(world.owner, second.id))["project_id"] == (
        world.other_general if by_connection else world.general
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
    ):
        assert (
            await move(world.owner, world.general, world.secret, **selection)
        ).status_code == 422


async def test_cross_workspace_uses_next_level_and_rejects_missing_rank(db, world):
    for rank in (15, 40):
        level = await world.owner.client.post(
            f"/workspaces/{world.acme}/levels",
            json={"rank": rank, "name": f"Level {rank}", "color": "#135790"},
        )
        assert level.is_success
    source = await imported(db, world.general, "mapped", level_rank=15)
    fact = await extracted(db, "Its fact", source)
    high = await imported(db, world.general, "too high", level_rank=40)
    response = await move(world.owner, world.general, world.other_general, filters={})
    assert response.status_code == 409, response.text
    assert (await get(world.owner, high.id))["project_id"] == world.general
    response = await move(
        world.owner, world.general, world.other_general, item_ids=[str(source.id)]
    )
    assert response.is_success, response.text
    for item in (source, fact):
        after = await get(world.owner, item.id)
        assert (after["workspace_id"], after["level_rank"]) == (world.other, 20)


async def test_settings_moves_a_connections_imports_across_prior_projects(db, world, monkeypatch):
    from .connection_fakes import install
    from .test_connections_api import create

    install(monkeypatch)
    connection = await create(world.owner, world.acme, project_id=world.general)
    first = await imported(db, world.secret, "previous destination")
    second = await imported(db, world.general, "current destination")
    unrelated = await imported(db, world.general, "another connection")
    first.connection_id = second.connection_id = uuid.UUID(connection["id"])
    await db.commit()
    url = f"/connections/{connection['id']}/memory/items/move"
    target = {"target_project_id": world.other_general}
    assert (await world.editor.client.post(url, json=target)).status_code == 403
    response = await world.owner.client.post(url, json=target)
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 2}
    assert (await world.owner.client.post(url, json=target)).json() == {"moved": 0}
    assert (await get(world.owner, unrelated.id))["project_id"] == world.general
    for item in (first, second):
        assert (await get(world.owner, item.id))["project_id"] == world.other_general
    assert (await world.owner.client.get(f"/connections/{connection['id']}")).json()[
        "project_id"
    ] == world.general


async def test_filter_search_moves_only_the_matching_imports(db, world):
    matching = await imported(db, world.general, "parsley", labels=["kitchen"])
    other = await imported(db, world.general, "parsley seeds")
    unrelated = await imported(db, world.general, "basil", labels=["kitchen"])
    await note(world.owner, world.general, "parsley by hand", labels=["kitchen"])
    response = await move(
        world.owner, world.general, world.secret, filters={"q": "parsley", "label": "kitchen"}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 1}
    assert (await get(world.owner, matching.id))["project_id"] == world.secret
    for item in (other, unrelated):
        assert (await get(world.owner, item.id))["project_id"] == world.general


async def test_explicit_ids_must_be_readable_imports_in_the_source(db, world, api):
    target = (await api.create_project(world.owner, world.acme, "Target"))["id"]
    visible = await imported(db, world.general, "visible")
    hidden = await imported(db, world.general, "hidden", level_rank=30)
    elsewhere = await imported(db, world.secret, "elsewhere")
    manual = await note(world.owner, world.general, "Manual", level_rank=0)
    for invalid in (hidden.id, elsewhere.id, manual["id"], uuid.uuid4()):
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
    await api.add(world.owner, world.other, world.admin, role="editor", clearance_rank=10)
    response = await move(world.admin, world.general, world.other_general, item_ids=[str(root.id)])
    assert response.status_code == 403
    assert response.json()["code"] == "permission.level_above_clearance"


async def test_ingest_collision_and_saved_content_remain_intact(db, world):
    from syna.pages.models import ContentDependency

    async def push(project):
        response = await world.owner.client.post(
            "/ingest",
            json={
                "project_id": project,
                "external_id": "issue-1",
                "title": "Issue",
                "body": "Body",
            },
        )
        assert response.is_success, response.text
        return response.json()["item"]["id"]

    source, duplicate = await push(world.general), await push(world.secret)
    response = await move(world.owner, world.general, world.secret, item_ids=[source])
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "memory.move_duplicate"
    assert (await get(world.owner, duplicate))["project_id"] == world.secret

    saved = await note(world.owner, world.general, "Saved answer")
    db.add(
        ContentDependency(
            workspace_id=uuid.UUID(world.acme),
            target_id=uuid.UUID(saved["id"]),
            target_kind="memory_item",
            source_ids=[uuid.UUID(source)],
        )
    )
    await db.commit()
    response = await move(world.owner, world.general, world.other_general, item_ids=[source])
    assert response.status_code == 409
    assert response.json()["code"] == "memory.move_dependency"
    assert (await get(world.owner, source))["project_id"] == world.general
    assert (await get(world.owner, saved["id"]))["body"] == "Body of Saved answer"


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
            f"/workspaces/{world.other}/levels",
            json={
                "rank": 50,
                "name": "Destination restricted",
                "color": "#135790",
            },
        )
    ).is_success
    response = await move(
        world.owner, world.general, world.other_general, connection_id=str(connection)
    )
    assert response.is_success, response.text
    assert (await get(world.owner, ids["1"]))["level_rank"] == 50
    scenario.pages.append([item(2, restricted=True), item(3)])
    await sync(connection)
    after = await items_of(db, connection)
    for key in ("1", "2"):
        assert (after[key].id, after[key].level_rank, str(after[key].project_id)) == (
            ids[key],
            50,
            world.other_general,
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
