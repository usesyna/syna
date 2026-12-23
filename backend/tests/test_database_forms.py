"""Forms grant submission access without granting read access to the database."""

import asyncio
import hashlib
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from httpx import AsyncClient
from pydantic import HttpUrl
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, permissions, ratelimit
from syna.databases import forms, rows
from syna.databases.form_routes import (
    accepted_address_limiter,
    address_limiter,
    form_limiter,
    internal_limiter,
)
from syna.databases.models import Database, DatabaseForm, DatabaseRow, DatabaseView
from syna.databases.properties import Schema
from syna.db import SessionLocal
from syna.notifications.models import Notification
from syna.pages.models import Page
from syna.sharing.limits import public_limiter

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, option_id, run_query


@pytest.fixture(autouse=True)
def form_limits():
    limiters = (
        public_limiter,
        address_limiter,
        accepted_address_limiter,
        form_limiter,
        internal_limiter,
    )
    for limiter in limiters:
        limiter.clear()
    yield
    for limiter in limiters:
        limiter.clear()


@pytest.fixture
async def intake(world: World) -> dict:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings",
        json={"public_links": "editors", "public_links_show_workspace": True},
    )
    assert response.status_code == 200, response.text
    editor = world.editor
    database = await create_database(editor, world.general, "Private database name", level_rank=10)
    await create_row(editor, database, "Other response")
    category = await add_property(
        editor,
        database,
        "Internal category",
        "select",
        options=[{"name": "Feedback"}, {"name": "Secret category"}],
    )
    status = await add_property(
        editor,
        database,
        "Hidden workflow",
        "status",
        options=[{"name": "Queued", "group": "to_do"}],
    )
    person = await add_property(editor, database, "Assignee", "person")
    route = f"/databases/{database['id']}"
    response = await editor.client.post(
        f"{route}/views", json={"name": "Send feedback", "layout": "form"}
    )
    assert response.status_code == 201, response.text
    view = response.json()["id"]
    manager = f"{route}/forms/{view}"
    settings = {
        "enabled": True,
        "allow_internal": True,
        "description": "Tell us what happened.",
        "confirmation": "Thanks for your feedback.",
        "notify_user_ids": [str(world.admin.id), str(world.viewer.id)],
        "fields": [
            {
                "property_id": "title",
                "property_type": "title",
                "label": "Subject",
                "required": True,
            },
            {
                "property_id": category["id"],
                "property_type": "select",
                "label": "Category",
                "option_ids": [option_id(category, "Feedback")],
                "default": option_id(category, "Feedback"),
            },
            {
                "property_id": status["id"],
                "property_type": "status",
                "hidden": True,
                "default": option_id(status, "Queued"),
            },
            {"property_id": person["id"], "property_type": "person"},
        ],
    }
    response = await editor.client.put(manager, json=settings)
    assert response.status_code == 200, response.text
    response = await editor.client.patch(f"{manager}/accepting", json={"enabled": True})
    assert response.status_code == 200, response.text
    return {
        "database": database,
        "manager": manager,
        "internal": f"/database-forms/{view}",
        "settings": settings,
        "status": status,
        "person": person,
        "category": category,
    }


async def publish(editor: Actor, manager: str) -> str:
    preview = await editor.client.get(f"{manager}/public-preview")
    assert preview.status_code == 200, preview.text
    response = await editor.client.post(
        f"{manager}/public-link", json={"confirm": True, "digest": preview.json()["digest"]}
    )
    assert response.status_code == 200, response.text
    return "/public/forms/" + urlsplit(response.json()["public_url"]).path.rsplit("/", 1)[1]


def watch_write_locks(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncMock, AsyncMock]:
    project = AsyncMock(wraps=permissions.lock_active_tenancy)
    schema = AsyncMock(wraps=rows.lock_with_partners)
    monkeypatch.setattr(permissions, "lock_active_tenancy", project)
    monkeypatch.setattr(rows, "lock_with_partners", schema)
    return project, schema


async def test_internal_intake_does_not_grant_row_read_access(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    internal = intake["internal"]
    viewer = world.viewer.client
    assert (await viewer.get(f"/databases/{intake['database']['id']}")).status_code == 404
    assert (await viewer.get(intake["manager"])).status_code == 404
    assert (await world.outsider.client.get(internal)).status_code == 404
    assert (await anonymous.get(internal)).status_code == 401
    response = await viewer.get(internal)
    assert response.status_code == 200, response.text
    assert [field["label"] for field in response.json()["fields"]] == [
        "Subject",
        "Category",
        "Assignee",
    ]
    for private in (
        "Other response",
        "Private database name",
        "Hidden workflow",
        "Secret category",
    ):
        assert private not in response.text
    receipt = await viewer.post(
        f"{internal}/submissions", json={"values": {"title": "My own feedback"}}
    )
    assert receipt.status_code == 201, receipt.text
    assert receipt.json() == {
        "confirmation": "Thanks for your feedback.",
        "redirect_url": None,
        "values": {"title": "My own feedback"},
    }
    result = await run_query(world.editor, intake["database"])
    row = next(row for row in result["rows"] if row["title"] == "My own feedback")
    assert row["level_rank"] == 10
    assert row["created_by_id"] == str(world.viewer.id)
    assert row["public_form_submission"] is False
    assert (await viewer.get(f"/database-rows/{row['id']}")).status_code == 404
    settings = {**intake["settings"], "allow_internal": False}
    assert (await world.editor.client.put(intake["manager"], json=settings)).status_code == 200
    assert (await viewer.get(internal)).status_code == 404


async def test_public_intake_uses_only_confirmed_fields_and_notifies_readers(
    world: World, anonymous: AsyncClient, intake: dict, db: AsyncSession
) -> None:
    path = await publish(world.editor, intake["manager"])
    response = await anonymous.get(path)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert [field["label"] for field in response.json()["fields"]] == ["Subject", "Category"]
    assert [choice["name"] for choice in response.json()["fields"][1]["choices"]] == ["Feedback"]
    for private in (
        "Acme",
        "Other response",
        "Private database name",
        "Hidden workflow",
        "Secret category",
        "Assignee",
        "Queued",
        "Olivia Owner",
    ):
        assert private not in response.text
    for unexpected in (
        {intake["status"]["id"]: "Queued"},
        {intake["category"]["id"]: option_id(intake["category"], "Secret category")},
        {intake["person"]["id"]: [str(world.owner.id)]},
    ):
        refused = await anonymous.post(
            f"{path}/submissions", json={"values": {"title": "Forbidden", **unexpected}}
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == "database_form.invalid"
    text = "<script>untrusted content</script>"
    receipt = await anonymous.post(f"{path}/submissions", json={"values": {"title": text}})
    assert receipt.status_code == 201, receipt.text
    assert receipt.json() == {"confirmation": "Thanks for your feedback.", "redirect_url": None}
    result = await run_query(world.editor, intake["database"])
    assert len(result["rows"]) == 2
    row = next(row for row in result["rows"] if row["title"] == text)
    assert row["public_form_submission"] is True
    assert row["created_by_id"] is None
    assert row["level_rank"] == 10
    assert row["values"][intake["status"]["id"]] == option_id(intake["status"], "Queued")
    assert row["values"][intake["category"]["id"]] == option_id(intake["category"], "Feedback")
    recipients = await db.scalars(
        select(Notification.user_id).where(Notification.kind == "database_form_submission")
    )
    assert list(recipients) == [world.admin.id]


async def test_public_link_requires_a_current_preview_and_can_be_closed_or_revoked(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    editor = world.editor.client
    manager = intake["manager"]
    preview = (await editor.get(f"{manager}/public-preview")).json()
    path = f"{manager}/public-link"
    assert (
        await editor.post(path, json={"confirm": False, "digest": preview["digest"]})
    ).status_code == 422
    changed = {**intake["settings"], "description": "A change for the preview"}
    assert (await editor.put(manager, json=changed)).status_code == 200
    assert (
        await editor.post(path, json={"confirm": True, "digest": preview["digest"]})
    ).status_code == 409
    link = await publish(world.editor, manager)
    assert (await anonymous.get(link)).status_code == 200
    assert (await editor.patch(f"{manager}/accepting", json={"enabled": False})).status_code == 200
    assert (await anonymous.get(link)).status_code == 404
    assert (
        await anonymous.post(f"{link}/submissions", json={"values": {"title": "Too late"}})
    ).status_code == 404
    assert (await world.viewer.client.get(intake["internal"])).status_code == 404
    assert (await editor.put(manager, json=changed)).status_code == 200
    assert (await anonymous.get(link)).status_code == 404
    assert (await editor.patch(f"{manager}/accepting", json={"enabled": True})).status_code == 200
    assert (await anonymous.get(link)).status_code == 404
    link = await publish(world.editor, manager)
    assert (await editor.delete(path)).status_code == 204
    replacement = await publish(world.editor, manager)
    assert link != replacement
    assert (await anonymous.get(link)).status_code == 404
    assert (
        await anonymous.post(f"{link}/submissions", json={"values": {"title": "Revoked"}})
    ).status_code == 404


@pytest.mark.parametrize("limiter", [address_limiter, form_limiter], ids=["address", "form"])
async def test_submissions_are_rate_limited(
    world: World, anonymous: AsyncClient, intake: dict, monkeypatch: pytest.MonkeyPatch, limiter
) -> None:
    monkeypatch.setattr(limiter, "limit", 1)
    path = await publish(world.editor, intake["manager"])
    body = {"values": {"title": "Once"}}
    assert (await anonymous.post(f"{path}/submissions", json=body)).status_code == 201
    project, schema = watch_write_locks(monkeypatch)
    throttled = await anonymous.post(f"{path}/submissions", json=body)
    assert throttled.status_code == 429, throttled.text
    assert int(throttled.headers["Retry-After"]) > 0
    project.assert_not_awaited()
    schema.assert_not_awaited()
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 2


async def test_former_member_is_rejected_and_throttled_before_write_locks(
    world: World, intake: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = world.viewer.client
    assert (await viewer.get(intake["internal"])).status_code == 200
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.status_code == 204, removed.text
    monkeypatch.setattr(internal_limiter, "limit", 1)
    project, schema = watch_write_locks(monkeypatch)
    path = f"{intake['internal']}/submissions"
    body = {"values": {"title": "Former member"}}
    assert (await viewer.post(path, json=body)).status_code == 404
    project.assert_not_awaited()
    schema.assert_not_awaited()
    limited = await viewer.post(path, json=body)
    assert limited.status_code == 429, limited.text
    assert limited.json()["code"] == "database_form.throttled"
    assert int(limited.headers["Retry-After"]) > 0
    project.assert_not_awaited()
    schema.assert_not_awaited()


async def test_malformed_public_submissions_are_throttled_before_buffering(
    anonymous: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(address_limiter, "limit", 1)
    path = "/public/forms/unknown-token/submissions"
    headers = {"Content-Type": "application/json"}
    first = await anonymous.post(path, content=b"{", headers=headers)
    assert first.status_code == 422, first.text

    body_read = False

    async def malformed_body():
        nonlocal body_read
        body_read = True
        yield b"{"

    second = await anonymous.post(path, content=malformed_body(), headers=headers)
    assert second.status_code == 429, second.text
    assert not body_read
    assert int(second.headers["Retry-After"]) > 0
    assert second.headers["Cache-Control"] == "no-store"


async def test_delayed_public_body_counts_in_its_acceptance_window(
    world: World, anonymous: AsyncClient, intake: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = await publish(world.editor, intake["manager"]) + "/submissions"
    now = 100.0
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(monotonic=lambda: now))
    reading = asyncio.Event()
    release = asyncio.Event()

    async def delayed_body():
        reading.set()
        await release.wait()
        yield b'{"values":{"title":"Delayed response"}}'

    async with asyncio.TaskGroup() as group:
        delayed = group.create_task(
            anonymous.post(
                path, content=delayed_body(), headers={"Content-Type": "application/json"}
            )
        )
        try:
            await asyncio.wait_for(reading.wait(), timeout=5)
            now += 61
            for index in range(10):
                response = await anonymous.post(
                    path, json={"values": {"title": f"Response {index}"}}
                )
                assert response.status_code == 201, response.text
        finally:
            release.set()

    throttled = delayed.result()
    assert throttled.status_code == 429, throttled.text
    assert int(throttled.headers["Retry-After"]) > 0
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 11


@pytest.mark.parametrize("public", [False, True], ids=["internal", "public"])
async def test_submission_rechecks_accepting_after_preflight(
    world: World,
    anonymous: AsyncClient,
    intake: dict,
    monkeypatch: pytest.MonkeyPatch,
    public: bool,
) -> None:
    if public:
        path = await publish(world.editor, intake["manager"])
        caller = anonymous
    else:
        path = intake["internal"]
        caller = world.viewer.client
    lock = forms.lock_submission

    async def close_then_lock(session, opened, **locator):
        response = await world.editor.client.patch(
            f"{intake['manager']}/accepting", json={"enabled": False}
        )
        assert response.status_code == 200, response.text
        return await lock(session, opened, **locator)

    monkeypatch.setattr(forms, "lock_submission", close_then_lock)
    response = await caller.post(f"{path}/submissions", json={"values": {"title": "Too late"}})
    assert response.status_code == 404, response.text
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 1


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "//example.org", "https://bad.example\\@good.example"]
)
async def test_redirect_must_be_a_safe_web_address(world: World, intake: dict, url: str) -> None:
    invalid = await world.editor.client.put(
        intake["manager"], json={**intake["settings"], "redirect_url": url}
    )
    assert invalid.status_code == 422, invalid.text


OVERLONG_URL = "https://example.org/" + "é" * 400


async def test_redirect_expansion_is_rejected_without_corrupting_the_saved_form(
    world: World, intake: dict, db: AsyncSession
) -> None:
    editor = world.editor.client
    manager = intake["manager"]
    settings = {**intake["settings"], "redirect_url": "https://example.org/thanks"}
    assert (await editor.put(manager, json=settings)).status_code == 200
    denied = await editor.put(manager, json={**settings, "redirect_url": OVERLONG_URL})
    assert denied.status_code == 422, denied.text
    assert denied.json()["code"] == "database_form.invalid"
    assert (await editor.get(manager)).json()["settings"]["redirect_url"] == settings[
        "redirect_url"
    ]

    form = await db.get(DatabaseForm, uuid.UUID(manager.rsplit("/", 1)[1]))
    assert form is not None
    form.settings = {**form.settings, "redirect_url": str(HttpUrl(OVERLONG_URL))}
    await db.commit()
    reopened = await editor.get(manager)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["settings"]["redirect_url"] is None
    assert (await editor.put(manager, json=settings)).status_code == 200


async def test_expanding_submitted_url_does_not_expose_property_name(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    private = "Internal escalation destination"
    prop = await add_property(world.editor, intake["database"], private, "url")
    settings = {
        **intake["settings"],
        "fields": [
            *intake["settings"]["fields"],
            {"property_id": prop["id"], "property_type": "url", "label": "Website"},
        ],
    }
    assert (await world.editor.client.put(intake["manager"], json=settings)).status_code == 200
    path = await publish(world.editor, intake["manager"])
    response = await anonymous.post(
        f"{path}/submissions", json={"values": {"title": "Link", prop["id"]: OVERLONG_URL}}
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "database_form.invalid"
    assert private not in response.text
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 1


@pytest.mark.parametrize("change", ["trash", "move", "level"])
async def test_database_lifecycle_requires_fresh_public_confirmation(
    world: World, anonymous: AsyncClient, intake: dict, change: str
) -> None:
    link = await publish(world.editor, intake["manager"])
    owner = world.owner.client
    page = f"/pages/{intake['database']['id']}"
    assert (await anonymous.get(link)).status_code == 200
    if change == "trash":
        assert (await owner.delete(page)).status_code == 204
    elif change == "move":
        moved = await owner.post(
            f"{page}/move", json={"project_id": world.secret, "parent_id": None}
        )
        assert moved.status_code == 200, moved.text
    else:
        raised = await owner.put(f"{page}/level", json={"level_rank": 30})
        assert raised.status_code == 200, raised.text
    assert (await anonymous.get(link)).status_code == 404

    if change == "trash":
        restored = await owner.post(f"{page}/restore")
    elif change == "move":
        restored = await owner.post(
            f"{page}/move",
            json={"project_id": world.general, "parent_id": None, "confirm_widening": True},
        )
    else:
        restored = await owner.put(
            f"{page}/level", json={"level_rank": 10, "confirm_lowering": True}
        )
    assert restored.status_code == 200, restored.text
    assert (await anonymous.get(link)).status_code == 404
    payload = {"values": {"title": "Feedback"}}
    assert (await anonymous.post(f"{link}/submissions", json=payload)).status_code == 404
    assert await publish(world.editor, intake["manager"]) == link
    assert (await anonymous.post(f"{link}/submissions", json=payload)).status_code == 201


async def test_purged_restricted_form_response_stays_out_of_the_admin_audit(
    api: Api, world: World, anonymous: AsyncClient, intake: dict
) -> None:
    path = await publish(world.editor, intake["manager"])
    response = await anonymous.post(f"{path}/submissions", json={"values": {"title": "Feedback"}})
    assert response.status_code == 201, response.text
    [entry] = await api.audit(world.admin, world.acme, action="database_form.submit")
    row_id = entry["metadata"]["row_id"]
    row = f"/database-rows/{row_id}"
    owner = world.owner.client
    raised = await owner.put(f"/pages/{row_id}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    assert await api.audit(world.admin, world.acme, action="database_form.submit") == []
    assert (await owner.delete(row)).status_code == 204
    assert (await owner.post(f"{row}/purge")).status_code == 204
    assert (
        await world.admin.client.get(f"/databases/{intake['database']['id']}")
    ).status_code == 200
    assert await api.audit(world.admin, world.acme, action="database_form.submit") == []
    [record] = await api.audit(world.owner, world.acme, action="database_form.submit")
    assert record["id"] == entry["id"]


async def test_public_form_applies_hidden_assignee_without_exposing_it(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    assignee = str(world.viewer.id)
    person_id = intake["person"]["id"]
    settings = intake["settings"]
    settings["fields"][-1] = {
        "property_id": person_id,
        "property_type": "person",
        "hidden": True,
        "default": [assignee],
    }
    assert (await world.editor.client.put(intake["manager"], json=settings)).status_code == 200
    path = await publish(world.editor, intake["manager"])
    shown = await anonymous.get(path)
    assert shown.status_code == 200, shown.text
    assert person_id not in shown.text
    assert assignee not in shown.text
    receipt = await anonymous.post(
        f"{path}/submissions", json={"values": {"title": "Assigned feedback"}}
    )
    assert receipt.status_code == 201, receipt.text
    assert assignee not in receipt.text
    result = await run_query(world.editor, intake["database"])
    row = next(row for row in result["rows"] if row["title"] == "Assigned feedback")
    assert row["values"][person_id] == [assignee]


async def test_removed_hidden_assignee_is_omitted_and_marks_public_form_for_review(
    world: World, anonymous: AsyncClient, intake: dict, db: AsyncSession
) -> None:
    editor = world.editor.client
    manager = intake["manager"]
    person_id = intake["person"]["id"]
    assignee = str(world.viewer.id)
    settings = {**intake["settings"], "notify_user_ids": [str(world.admin.id)]}
    settings["fields"][-1] = {
        "property_id": person_id,
        "property_type": "person",
        "hidden": True,
        "default": [assignee, str(world.owner.id)],
    }
    saved = await editor.put(manager, json=settings)
    assert saved.status_code == 200, saved.text
    assert saved.json()["needs_attention"] is False
    path = await publish(world.editor, manager)
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{assignee}")
    assert removed.status_code == 204, removed.text
    shown = await anonymous.get(path)
    assert shown.status_code == 200, shown.text
    receipt = await anonymous.post(
        f"{path}/submissions", json={"values": {"title": "Unassigned feedback"}}
    )
    assert receipt.status_code == 201, receipt.text
    for response in (shown, receipt):
        assert "needs_attention" not in response.json()
        assert person_id not in response.text
        assert assignee not in response.text
    result = await run_query(world.editor, intake["database"])
    row = next(row for row in result["rows"] if row["title"] == "Unassigned feedback")
    assert row["values"][person_id] == []
    stored = await db.get(DatabaseRow, uuid.UUID(row["id"]))
    assert stored is not None
    assert person_id not in stored.values
    form = await db.get(DatabaseForm, uuid.UUID(manager.rsplit("/", 1)[1]))
    assert form is not None
    assert form.needs_attention
    state = await editor.get(manager)
    assert state.status_code == 200, state.text
    assert state.json()["needs_attention"]
    assert state.json()["public_active"]
    settings["fields"][-1]["default"] = [str(world.owner.id)]
    repaired = await editor.put(manager, json=settings)
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["needs_attention"] is False


async def test_removed_hidden_assignee_returns_a_generic_submission_error(
    world: World, intake: dict
) -> None:
    settings = intake["settings"]
    settings["fields"][-1] = {
        "property_id": intake["person"]["id"],
        "property_type": "person",
        "hidden": True,
        "default": [str(world.viewer.id)],
    }
    assert (await world.editor.client.put(intake["manager"], json=settings)).status_code == 200
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.viewer.id}")
    assert removed.status_code == 204, removed.text
    response = await world.admin.client.post(
        f"{intake['internal']}/submissions", json={"values": {"title": "Feedback"}}
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "database_form.invalid"
    assert intake["person"]["name"] not in response.text
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 1


async def test_workspace_switch_requires_new_public_confirmation(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    link = await publish(world.editor, intake["manager"])
    settings = f"/workspaces/{world.acme}/settings"
    for mode in ("off", "editors"):
        assert (
            await world.owner.client.patch(settings, json={"public_links": mode})
        ).status_code == 200
        assert (await anonymous.get(link)).status_code == 404
    assert (await world.viewer.client.get(intake["internal"])).status_code == 200
    assert await publish(world.editor, intake["manager"]) == link


async def test_required_and_unsupported_fields_are_rejected(
    world: World, anonymous: AsyncClient, intake: dict
) -> None:
    path = await publish(world.editor, intake["manager"])
    required = await anonymous.post(f"{path}/submissions", json={"values": {}})
    assert required.status_code == 422
    assert required.json()["code"] == "database_form.required"
    files = await add_property(world.editor, intake["database"], "Attachments", "files")
    changed = {
        **intake["settings"],
        "fields": [
            *intake["settings"]["fields"],
            {"property_id": files["id"], "property_type": "files"},
        ],
    }
    denied = await world.editor.client.put(intake["manager"], json=changed)
    assert denied.status_code == 422


async def test_public_submission_enqueues_the_same_property_rule_as_row_creation(
    world: World, anonymous: AsyncClient, intake: dict, db: AsyncSession
) -> None:
    status = intake["status"]
    rule = await world.editor.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "Notify on queued feedback",
            "project_id": world.general,
            "trigger": {
                "type": "property_changed",
                "property": status["id"],
                "to": option_id(status, "Queued"),
            },
            "action": {
                "type": "database_action",
                "database_id": intake["database"]["id"],
                "operation": "notify",
                "recipient_property": intake["person"]["id"],
            },
        },
    )
    assert rule.status_code == 201, rule.text
    path = await publish(world.editor, intake["manager"])
    response = await anonymous.post(f"{path}/submissions", json={"values": {"title": "Queue me"}})
    assert response.status_code == 201, response.text
    rows = (await run_query(world.editor, intake["database"]))["rows"]
    submitted = next(row for row in rows if row["title"] == "Queue me")
    queued = await db.scalars(
        text("""
            SELECT args->>'page_id'
            FROM procrastinate_jobs
            WHERE task_name = 'automations.run_rule' AND args->>'rule_id' = :rule_id
            """),
        {"rule_id": rule.json()["id"]},
    )
    assert list(queued) == [submitted["id"]]


async def test_blank_and_omitted_statuses_do_not_use_database_defaults(
    world: World, anonymous: AsyncClient, intake: dict, db: AsyncSession
) -> None:
    editor = world.editor
    database = intake["database"]
    status = await add_property(
        editor,
        database,
        "Workflow",
        "status",
        options=[
            {"name": "Escalated", "group": "to_do"},
            {"name": "Feedback", "group": "complete"},
        ],
    )
    omitted = await add_property(
        editor, database, "Other workflow", "status", options=[{"name": "New", "group": "to_do"}]
    )
    escalated = option_id(status, "Escalated")
    manual = await create_row(editor, database, "Manually created")
    assert manual["values"][status["id"]] == escalated
    assert manual["values"][omitted["id"]] == option_id(omitted, "New")
    feedback = option_id(status, "Feedback")
    settings = {
        **intake["settings"],
        "fields": [
            *intake["settings"]["fields"],
            {"property_id": status["id"], "property_type": "status", "option_ids": [feedback]},
        ],
    }
    assert (await editor.client.put(intake["manager"], json=settings)).status_code == 200
    rule = await editor.client.post(
        f"/workspaces/{world.acme}/automation-rules",
        json={
            "name": "Notify on escalation",
            "project_id": world.general,
            "trigger": {"type": "property_changed", "property": status["id"], "to": escalated},
            "action": {
                "type": "database_action",
                "database_id": database["id"],
                "operation": "notify",
                "recipient_property": intake["person"]["id"],
            },
        },
    )
    assert rule.status_code == 201, rule.text
    path = await publish(editor, intake["manager"])
    for title, values in (
        ("Absent", {}),
        ("Blank", {status["id"]: None}),
        ("Explicit", {status["id"]: feedback}),
    ):
        response = await anonymous.post(
            f"{path}/submissions", json={"values": {"title": title, **values}}
        )
        assert response.status_code == 201, response.text
    submitted = {
        row["title"]: row["values"]
        for row in (await run_query(editor, database))["rows"]
        if row["public_form_submission"]
    }
    assert submitted.keys() == {"Absent", "Blank", "Explicit"}
    assert submitted["Absent"].get(status["id"]) is None
    assert submitted["Blank"].get(status["id"]) is None
    assert submitted["Explicit"][status["id"]] == feedback
    assert all(values.get(omitted["id"]) is None for values in submitted.values())
    assert not await db.scalar(
        text("""
            SELECT EXISTS (
                SELECT 1 FROM procrastinate_jobs
                WHERE task_name = 'automations.run_rule' AND args->>'rule_id' = :rule_id
            )
            """),
        {"rule_id": rule.json()["id"]},
    )


async def test_form_view_redo_keeps_a_collaborator_public_link(world: World, intake: dict) -> None:
    editor = world.editor.client
    collaborator = world.owner.client
    view = intake["manager"].rsplit("/", 1)[-1]
    url = f"/database-views/{view}"
    deleted = await editor.delete(url, params={"remember": True})
    assert deleted.status_code == 204, deleted.text
    restored = await editor.post(
        f"/databases/{intake['database']['id']}/views/{view}/restore",
        params={"undo_token": deleted.headers["X-Undo-Token"]},
    )
    assert restored.status_code == 200, restored.text

    manager = intake["manager"]
    opened = await collaborator.patch(f"{manager}/accepting", json={"enabled": True})
    assert opened.status_code == 200, opened.text
    public = await publish(world.owner, manager)

    redo = await editor.delete(url, params={"undo_token": restored.headers["X-Undo-Token"]})
    assert redo.status_code == 409, redo.text
    assert redo.json()["detail"] == change_history.MESSAGE
    assert (await collaborator.get(public)).status_code == 200


async def conditional(editor: Actor, intake: dict, values: list[str]) -> dict:
    """The form of ``intake`` with a contact asked only for some categories."""
    contact = await add_property(editor, intake["database"], "Contact", "text")
    settings = (await editor.client.get(intake["manager"])).json()["settings"]
    category = settings["fields"][1]["property_id"]
    settings["fields"].insert(
        2,
        {
            "property_id": contact["id"],
            "property_type": "text",
            "required": True,
            "show_when": {"property_id": category, "values": values},
        },
    )
    saved = await editor.client.put(intake["manager"], json=settings)
    return {"response": saved, "category": category, "contact": contact["id"]}


async def test_a_field_is_asked_only_for_the_answers_that_show_it(
    anonymous: AsyncClient, world: World, intake: dict
) -> None:
    editor = world.editor
    settings = (await editor.client.get(intake["manager"])).json()["settings"]
    feedback = settings["fields"][1]["option_ids"][0]
    form = await conditional(editor, intake, [feedback])
    assert form["response"].status_code == 200, form["response"].text
    path = await publish(editor, intake["manager"])
    shown = (await anonymous.get(path)).json()["fields"]
    assert [field["show_when"] for field in shown if field["id"] == form["contact"]] == [
        {"property_id": form["category"], "values": [feedback]}
    ]

    asked = await anonymous.post(f"{path}/submissions", json={"values": {"title": "One"}})
    assert (asked.status_code, asked.json()["code"]) == (422, "database_form.required")
    answered = await anonymous.post(
        f"{path}/submissions", json={"values": {"title": "Two", form["contact"]: "me@example.com"}}
    )
    assert answered.status_code == 201, answered.text
    # Another category: the contact is not required, and what was typed in it is not kept.
    other = await anonymous.post(
        f"{path}/submissions",
        json={"values": {"title": "Three", form["category"]: None, form["contact"]: "typed"}},
    )
    assert other.status_code == 201, other.text
    rows = (await run_query(editor, intake["database"]))["rows"]
    contacts = {row["title"]: row["values"].get(form["contact"]) for row in rows}
    assert contacts["Two"] == "me@example.com"
    assert not contacts["Three"]


async def test_a_condition_names_an_earlier_field_and_an_answer_it_offers(
    world: World, intake: dict
) -> None:
    refused = await conditional(world.editor, intake, [str(uuid.uuid4())])
    assert (refused["response"].status_code, refused["response"].json()["code"]) == (
        422,
        "database_form.invalid",
    )
    settings = (await world.editor.client.get(intake["manager"])).json()["settings"]
    first, second = settings["fields"][:2]
    first["show_when"] = {
        "property_id": second["property_id"],
        "values": second["option_ids"][:1],
    }
    late = await world.editor.client.put(intake["manager"], json=settings)
    assert late.status_code == 422


async def test_forms_confirmed_before_conditions_keep_their_digest(
    world: World, intake: dict
) -> None:
    """The digest of a form without conditions does not mention them."""
    preview = (await world.editor.client.get(f"{intake['manager']}/public-preview")).json()
    async with SessionLocal() as session:
        form = await session.get_one(DatabaseForm, uuid.UUID(intake["manager"].split("/")[-1]))
        view = await session.get_one(DatabaseView, form.id)
        page = await session.get_one(Page, view.database_id)
        database = await session.get_one(Database, view.database_id)
        content = forms._project(view.name, forms._settings(form), Schema(database.properties))
        fields = content.content.model_dump(mode="json")
        for field in fields["fields"]:
            del field["show_when"]
        before = {
            "form": fields,
            "hidden": content.hidden,
            "confirmation": form.settings["confirmation"],
            "redirect_url": form.settings["redirect_url"],
            "project": str(page.project_id),
            "level": page.level_rank,
        }
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    assert preview["digest"] == digest
