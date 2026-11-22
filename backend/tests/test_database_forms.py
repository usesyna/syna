"""Forms grant submission access without granting read access to the database."""

from urllib.parse import urlsplit

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.databases.form_routes import address_limiter, form_limiter
from syna.notifications.models import Notification
from syna.sharing.limits import public_limiter

from .conftest import Actor, World
from .database_support import add_property, create_database, create_row, option_id, run_query


@pytest.fixture(autouse=True)
def form_limits():
    for limiter in (public_limiter, address_limiter, form_limiter):
        limiter.clear()
    yield
    for limiter in (public_limiter, address_limiter, form_limiter):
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
    throttled = await anonymous.post(f"{path}/submissions", json=body)
    assert throttled.status_code == 429, throttled.text
    assert int(throttled.headers["Retry-After"]) > 0
    assert len((await run_query(world.editor, intake["database"]))["rows"]) == 2


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "//example.org", "https://bad.example\\@good.example"]
)
async def test_redirect_must_be_a_safe_web_address(world: World, intake: dict, url: str) -> None:
    invalid = await world.editor.client.put(
        intake["manager"], json={**intake["settings"], "redirect_url": url}
    )
    assert invalid.status_code == 422, invalid.text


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
