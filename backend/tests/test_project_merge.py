"""A project can become a page tree in another project of the same workspace."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.audit.models import AuditEvent
from syna.automations.models import AutomationRule
from syna.connections.models import Connection
from syna.databases.models import DatabaseForm
from syna.memory import service as memory
from syna.memory.models import FactEvidence, MemoryItem, MemoryKind
from syna.pages import dependencies
from syna.pages.models import ContentDependency, Page
from syna.sites.models import PublicSite, site_slug_reservations
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project

from .automation_support import create_rule
from .conftest import Api, World
from .connection_fakes import install
from .database_support import create_database, create_row
from .search_support import imported, note
from .test_connections_engine import connect
from .test_pages import create as create_page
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
    await create_page(world.owner, world.secret, "For owners", level_rank=30)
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


async def test_merge_requires_a_browser_session(world: World, api: Api) -> None:
    client, _ = await api.token(world.owner)
    params = {"target_project_id": world.general}
    preview = await client.get(f"{route(world.secret)}/preview", params=params)
    result = await client.post(route(world.secret), json={**params, "confirm_name": "Secret"})
    for response in (preview, result):
        assert response.status_code == 403
        assert response.json()["code"] == "auth.session_required"


async def test_preview_respects_a_restricted_memory_audience(
    world: World, db: AsyncSession
) -> None:
    await create_page(world.owner, world.secret, "Confidential", level_rank=30)
    audience = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.owner.id, world.viewer.id]
    )
    await imported(db, world.secret, "Restricted to an audience", audience_id=audience.id)
    response = await world.owner.client.get(
        f"{route(world.secret)}/preview", params={"target_project_id": world.general}
    )
    assert response.status_code == 200, response.text
    assert response.json()["counts"]["memory_items"] == 1
    assert response.json()["gained_access"] == [{"role": "viewer", "clearance_rank": 0, "count": 1}]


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
        ("cross_workspace", "project.merge_workspace"),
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
    if refusal == "cross_workspace":
        target = world.other_general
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
    result = await actor.client.post(
        route(source["id"]), json={"target_project_id": target, "confirm_name": name}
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
