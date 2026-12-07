"""Starting a project from a built-in project template."""

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.automations.models import AutomationRule
from syna.databases import presets
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.pages.models import Page
from syna.workspaces.models import Project

from .conftest import World


async def root_pages(world: World, project_id: str) -> list[tuple[str, str]]:
    response = await world.admin.client.get(f"/projects/{project_id}/pages")
    assert response.status_code == 200, response.text
    return [(page["title"], page["kind"]) for page in response.json()]


async def test_catalog_lists_the_parts_of_each_template_in_the_chosen_language(
    world: World,
) -> None:
    response = await world.viewer.client.get(
        f"/workspaces/{world.acme}/project-templates", params={"language": "it"}
    )
    assert response.status_code == 200, response.text
    catalog = {item["id"]: item for item in response.json()}
    assert list(catalog) == ["client", "release", "planning"]
    client = catalog["client"]
    assert client["name"] == "Progetto cliente"
    assert [page["title"] for page in client["pages"]] == [
        "One-pager di progetto",
        "Verbale di riunione",
    ]
    assert client["pages"][0]["sections"] == ["Obiettivo", "Perimetro", "Persone", "Tappe"]
    database = client["database"]
    assert database["title"] == "Decisioni"
    assert database["fields"][:2] == [
        {"name": "Decisione", "type": "title", "options": []},
        {"name": "Stato", "type": "status", "options": ["Proposta", "Presa", "Superata"]},
    ]
    assert database["views"] == [
        {"name": "Registro", "layout": "table", "group": None, "date": None, "filter": None},
        {
            "name": "Da riesaminare",
            "layout": "list",
            "group": None,
            "date": None,
            "filter": {
                "field": "Riesaminare il",
                "operator": "on_or_before",
                "options": [],
                "value": "today",
                "end": None,
                "literal_value": False,
                "literal_end": False,
            },
        },
    ]
    assert database["automations"] == ["Il giorno del riesame, avvisa chi ha deciso."]
    board = catalog["release"]["database"]["views"][1]
    assert (board["layout"], board["group"]) == ("board", "Stato")
    # Options the filter matches are named, so the preview shows the whole condition.
    at_risk = catalog["planning"]["database"]["views"][1]
    assert at_risk["filter"] == {
        "field": "Stato",
        "operator": "is_any_of",
        "options": ["A rischio", "Fuori strada"],
        "value": None,
        "end": None,
        "literal_value": False,
        "literal_end": False,
    }


async def test_project_starts_with_the_chosen_parts_and_paused_automations(
    world: World, db: AsyncSession
) -> None:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "Officina Riva",
            "default_level_rank": 10,
            "visibility": "private",
            "template": {"id": "client", "language": "en"},
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()["id"]
    assert await root_pages(world, project) == [
        ("Project one-pager", "doc"),
        ("Meeting notes", "doc"),
        ("Decisions", "database"),
    ]
    rules = list(
        await db.scalars(
            select(AutomationRule).where(AutomationRule.project_id == uuid.UUID(project))
        )
    )
    assert rules
    assert not any(rule.enabled for rule in rules)


async def test_template_parts_take_the_project_level_and_stay_with_its_readers(
    world: World, db: AsyncSession
) -> None:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "Officina Riva",
            "default_level_rank": 10,
            "visibility": "private",
            "template": {"id": "client", "language": "en"},
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()["id"]
    parts = (
        await db.execute(
            select(Page.id, Page.kind, Page.level_rank).where(Page.project_id == uuid.UUID(project))
        )
    ).all()
    assert sorted(str(kind) for _, kind, _ in parts) == ["database", "doc", "doc"]
    assert all(rank == 10 for *_, rank in parts)

    # A workspace member who was not added does not reach the private project.
    outside = await world.editor.client.get(f"/projects/{project}/pages")
    assert outside.status_code == 404, outside.text
    # A member below the level of the project sees none of its parts.
    added = await world.admin.client.post(
        f"/projects/{project}/members", json={"user_id": str(world.viewer.id)}
    )
    assert added.status_code == 201, added.text
    below = await world.viewer.client.get(f"/projects/{project}/pages")
    assert below.status_code == 200, below.text
    assert below.json() == []
    for page_id, *_ in parts:
        for reader in (world.editor, world.viewer):
            hidden = await reader.client.get(f"/pages/{page_id}")
            assert hidden.status_code == 404, hidden.text


async def test_a_template_project_starts_private_unless_the_visibility_is_given(
    world: World,
) -> None:
    async def create(name: str, **extra: Any) -> dict[str, Any]:
        response = await world.admin.client.post(
            f"/workspaces/{world.acme}/projects",
            json={"name": name, "default_level_rank": 0, **extra},
        )
        assert response.status_code == 201, response.text
        return response.json()

    template = {"id": "client", "language": "en"}
    private = await create("Officina Riva", template=template)
    assert private["visibility"] == "private"
    # Another member of the workspace, cleared for the level, does not reach it.
    hidden = await world.editor.client.get(f"/projects/{private['id']}/pages")
    assert hidden.status_code == 404, hidden.text

    shared = await create("Officina Nord", template=template, visibility="workspace")
    assert shared["visibility"] == "workspace"
    visible = await world.editor.client.get(f"/projects/{shared['id']}/pages")
    assert visible.status_code == 200, visible.text
    assert [page["title"] for page in visible.json()] == [
        "Project one-pager",
        "Meeting notes",
        "Decisions",
    ]

    blank = await create("Officina Sud")
    assert blank["visibility"] == "workspace"


async def test_an_explicit_null_visibility_is_rejected_and_nothing_is_created(
    world: World, db: AsyncSession
) -> None:
    for name, extra in (
        ("Null blank", {}),
        ("Null template", {"template": {"id": "client", "language": "en"}}),
    ):
        response = await world.admin.client.post(
            f"/workspaces/{world.acme}/projects",
            json={"name": name, "default_level_rank": 0, "visibility": None, **extra},
        )
        assert response.status_code == 422, response.text
        created = await db.scalar(
            select(Project.id).where(
                Project.workspace_id == uuid.UUID(world.acme), Project.name == name
            )
        )
        assert created is None


async def test_skipped_parts_are_left_out(world: World, db: AsyncSession) -> None:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "Spring launch",
            "default_level_rank": 0,
            "template": {
                "id": "release",
                "language": "it",
                "skip": ["retrospective", "automations"],
            },
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()["id"]
    assert await root_pages(world, project) == [
        ("Piano di lancio", "doc"),
        ("Issue tracker", "database"),
    ]
    rules = await db.scalars(
        select(AutomationRule.id).where(AutomationRule.project_id == uuid.UUID(project))
    )
    assert list(rules) == []


async def test_the_first_page_cannot_be_skipped_and_nothing_is_created(
    world: World, db: AsyncSession
) -> None:
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "No brief",
            "default_level_rank": 0,
            "template": {"id": "planning", "skip": ["project", "database"]},
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "project_template.part"
    assert response.json()["params"] == {"parts": ["project"]}
    created = await db.scalar(
        select(Project.id).where(
            Project.workspace_id == uuid.UUID(world.acme), Project.name == "No brief"
        )
    )
    assert created is None


async def test_a_failure_after_pages_are_written_rolls_back_the_whole_project(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_database = presets.create_from_database_preset

    async def fail_after_database(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        access = args[1]
        written = await session.scalar(
            select(func.count(Page.id)).where(Page.project_id == access.project_id)
        )
        assert written == 2
        await create_database(session, *args, **kwargs)
        raise ApiError(409, "test.injected", "Injected failure")

    monkeypatch.setattr(presets, "create_from_database_preset", fail_after_database)

    async def counts() -> tuple[int | None, ...]:
        async with SessionLocal() as other:
            workspace = uuid.UUID(world.acme)
            return (
                await other.scalar(
                    select(func.count(Project.id)).where(Project.workspace_id == workspace)
                ),
                await other.scalar(
                    select(func.count(Page.id)).where(Page.workspace_id == workspace)
                ),
                await other.scalar(select(func.count(AutomationRule.id))),
                await other.scalar(
                    select(func.count(AuditEvent.id)).where(AuditEvent.workspace_id == workspace)
                ),
            )

    before = await counts()
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "Half made",
            "default_level_rank": 0,
            "template": {"id": "client", "language": "en"},
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "test.injected"
    assert await counts() == before
