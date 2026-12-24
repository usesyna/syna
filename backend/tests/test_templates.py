"""Page templates and database presets through REST and MCP."""

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.audit.models import AuditEvent
from syna.automations import engine
from syna.automations.models import (
    AutomationMeetingTask,
    AutomationOnboardingProject,
    AutomationPageBlock,
    AutomationRule,
)
from syna.notifications.models import Notification
from syna.pages.markdown import markdown_blocks
from syna.templates.models import PageTemplate
from syna.workspaces.models import Project

from .conftest import BACKEND_DIR, Actor, Api, World
from .database_support import create_row, run_query, update_row
from .mcp_support import connect, ok
from .migration_support import historical_downgrade
from .search_support import note, run_jobs
from .test_pages import create, write
from .test_sharing import cite, paragraph, person, store, t
from .test_two_step import enrol
from .test_two_step_domains import require_two_step


async def save(actor: Actor, page: dict, name: str, **fields: object) -> str:
    response = await actor.client.post(
        f"/pages/{page['id']}/templates", json={"name": name, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def gallery(actor: Actor, workspace: str) -> dict:
    response = await actor.client.get(f"/workspaces/{workspace}/page-templates")
    assert response.status_code == 200, response.text
    return {entry["id"]: entry for entry in response.json()}


async def test_save_and_use_shared_and_personal_templates(world: World) -> None:
    source = await create(world.editor, world.general, "Original", icon="📄")
    await write(world.editor, source, "The saved text.")
    private = await save(world.editor, source, "Personal plan")
    shared = await save(world.editor, source, "Shared plan", shared=True)
    await write(world.editor, source, "A later edit.")

    owner = await gallery(world.owner, world.acme)
    editor = await gallery(world.editor, world.acme)
    viewer = await gallery(world.viewer, world.acme)
    assert private not in owner
    assert shared not in viewer
    assert editor[private]["scope"] == "personal"
    assert editor[shared]["scope"] == "workspace"
    assert owner[shared]["preview"].strip() == "The saved text."

    audit = await world.owner.client.get(
        f"/workspaces/{world.acme}/audit", params={"action": "page_template.save"}
    )
    assert audit.status_code == 200, audit.text
    assert [event["target_id"] for event in audit.json()["items"]] == [shared]

    parent = await create(world.admin, world.general, "Restricted parent", level_rank=20)
    url = f"/projects/{world.general}/pages/from-template"
    made = await world.admin.client.post(
        url, json={"template_id": shared, "parent_id": parent["id"]}
    )
    assert made.status_code == 201, made.text
    page = made.json()
    assert (page["title"], page["level_rank"], page["parent_id"], page["icon"]) == (
        "Shared plan",
        20,
        parent["id"],
        "📄",
    )
    body = (await world.admin.client.get(f"/pages/{page['id']}/content")).json()
    assert body["text"] == "The saved text."
    assert (await world.admin.client.post(url, json={"template_id": private})).status_code == 404
    cross_project = await world.owner.client.post(
        f"/projects/{world.secret}/pages/from-template", json={"template_id": shared}
    )
    # General is open to the whole workspace: its templates go anywhere.
    assert cross_project.status_code == 201, cross_project.text
    assert owner[shared]["project_id"] is None

    raised = await world.owner.client.put(f"/pages/{source['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert shared not in await gallery(world.editor, world.acme)
    assert (await world.editor.client.post(url, json={"template_id": shared})).status_code == 404


async def test_private_project_templates_are_invisible_to_other_members(world: World) -> None:
    source = await create(world.owner, world.secret, "Secret", level_rank=0)
    saved = await save(world.owner, source, "Secret title", shared=True)
    assert saved not in await gallery(world.editor, world.acme)
    entry = (await gallery(world.owner, world.acme))[saved]
    assert entry["project_id"] == world.secret
    # Its text would reach people who cannot open the project it comes from.
    outside = await world.owner.client.post(
        f"/projects/{world.general}/pages/from-template", json={"template_id": saved}
    )
    assert outside.status_code == 404


async def test_a_template_used_elsewhere_leaves_out_what_belongs_to_its_project(
    world: World,
) -> None:
    source = await create(world.editor, world.general, "Source")
    other = await create(world.editor, world.general, "Neighbour")
    mention = {"type": "pageMention", "attrs": {"pageId": other["id"]}}
    block = str(uuid.uuid4())
    await store(
        source["id"],
        paragraph(t("See "), mention),
        {"type": "syncedBlock", "attrs": {"syncedBlockId": block}},
    )
    saved = await save(world.editor, source, "Linked", shared=True)
    made = await world.owner.client.post(
        f"/projects/{world.secret}/pages/from-template", json={"template_id": saved}
    )
    assert made.status_code == 201, made.text
    body = (await world.owner.client.get(f"/pages/{made.json()['id']}/content")).json()
    assert other["id"] not in str(body)
    assert block not in str(body)


async def test_templates_are_renamed_and_deleted_by_who_manages_them(world: World) -> None:
    source = await create(world.editor, world.general, "Source", level_rank=0)
    saved = await save(world.editor, source, "First name", shared=True)
    url = f"/page-templates/{saved}"
    assert (await gallery(world.editor, world.acme))[saved]["can_manage"]
    assert (await gallery(world.admin, world.acme))[saved]["can_manage"]
    assert not (await gallery(world.viewer, world.acme))[saved]["can_manage"]
    assert (await world.viewer.client.patch(url, json={"name": "No"})).status_code == 404
    assert (await world.viewer.client.delete(url)).status_code == 404

    renamed = await world.admin.client.patch(url, json={"name": "Second name"})
    assert renamed.status_code == 204, renamed.text
    assert (await gallery(world.editor, world.acme))[saved]["name"] == "Second name"
    made = await world.editor.client.post(
        f"/projects/{world.general}/pages/from-template", json={"template_id": saved}
    )
    assert made.status_code == 201, made.text
    assert (await world.editor.client.delete(url)).status_code == 204
    assert saved not in await gallery(world.editor, world.acme)

    # Who made one keeps it also once they only read.
    again = await save(world.editor, source, "Mine", shared=False)
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert demoted.status_code == 200, demoted.text
    assert (await gallery(world.editor, world.acme))[again]["can_manage"]
    assert (await world.editor.client.delete(f"/page-templates/{again}")).status_code == 204
    assert (await world.editor.client.get(f"/pages/{made.json()['id']}")).status_code == 200


async def test_private_page_templates_follow_the_source_audience(world: World, api: Api) -> None:
    source = await create(world.editor, world.general, "Private draft", private=True)
    await write(world.editor, source, "Private template content.")
    saved = await save(world.editor, source, "Private template title", shared=True)
    assert saved in await gallery(world.editor, world.acme)
    assert saved not in await gallery(world.owner, world.acme)
    assert not await api.audit(world.owner, world.acme, action="page_template.save")

    url = f"/projects/{world.general}/pages/from-template"
    assert (await world.owner.client.post(url, json={"template_id": saved})).status_code == 404
    assert (await world.editor.client.post(url, json={"template_id": saved})).status_code == 409
    copied = await world.editor.client.post(
        url, json={"template_id": saved, "parent_id": source["id"]}
    )
    assert copied.status_code == 201, copied.text
    assert copied.json()["private"]
    assert (await world.owner.client.get(f"/pages/{copied.json()['id']}")).status_code == 404


async def test_agent_activity_combines_template_scopes_across_workspaces(
    api: Api, world: World
) -> None:
    me = (await world.editor.client.get("/auth/me")).json()
    personal = next(workspace for workspace in me["workspaces"] if workspace["kind"] == "personal")
    personal_project = await api.default_project(world.editor, personal["id"])
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        created = await ok(client, "create_page", project_id=world.general, title="Agent notes")
        other = await ok(
            client, "create_page", project_id=personal_project["id"], title="Personal notes"
        )
    page_id = created.data["page"]["id"]
    other_id = other.data["page"]["id"]

    response = await world.editor.client.get("/mcp/activity")
    assert response.status_code == 200, response.text
    assert [event["target_id"] for event in response.json()["items"]] == [other_id, page_id]
    assert response.json()["weekly_writes"] == {token["id"]: 2}

    raised = await world.owner.client.put(f"/pages/{page_id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    response = await world.editor.client.get("/mcp/activity")
    assert response.status_code == 200, response.text
    assert [event["target_id"] for event in response.json()["items"]] == [other_id]
    assert response.json()["weekly_writes"] == {token["id"]: 1}


async def test_citations_are_checked_at_save_and_at_use(world: World, db: AsyncSession) -> None:
    common = await note(db, world.owner, world.general, "General note", level_rank=10)
    restricted = await note(db, world.owner, world.secret, "Other project", level_rank=10)
    above = await note(db, world.owner, world.general, "Higher level", level_rank=20)
    gone = await note(db, world.owner, world.general, "Raised later", level_rank=10)
    source = await create(world.owner, world.general, "Plan")
    await store(
        source["id"],
        paragraph(
            t("Keep the readable citation."),
            cite(str(common.id)),
            cite(str(restricted.id)),
            cite(str(above.id)),
            cite(str(gone.id)),
        ),
    )
    template = await save(world.owner, source, "Plan template", shared=True)
    raised = await world.owner.client.put(f"/memory/items/{gone.id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    made = await world.editor.client.post(
        f"/projects/{world.general}/pages/from-template", json={"template_id": template}
    )
    assert made.status_code == 201, made.text
    body = await world.editor.client.get(f"/pages/{made.json()['id']}/content")
    assert body.status_code == 200
    assert str(common.id) in body.text
    assert all(str(item.id) not in body.text for item in (restricted, above, gone))


async def test_person_mentions_are_removed_from_new_and_existing_templates(
    world: World, db: AsyncSession
) -> None:
    source = await create(world.editor, world.general, "Original")
    await store(source["id"], paragraph(t("Keep this text."), person(world.outsider)))
    client = world.editor.client
    source_body = await client.get(f"/pages/{source['id']}/content")
    assert source_body.status_code == 200, source_body.text
    assert str(world.outsider.id) in source_body.text

    new_template = await save(world.editor, source, "New template")
    snapshot = await db.scalar(
        select(PageTemplate.content).where(PageTemplate.id == uuid.UUID(new_template))
    )
    assert snapshot is not None
    assert "userMention" not in str(snapshot)
    old_template = await save(world.editor, source, "Existing template")
    await db.execute(
        update(PageTemplate)
        .where(PageTemplate.id == uuid.UUID(old_template))
        .values(content=source_body.json()["content"])
    )
    await db.commit()

    for template in (new_template, old_template):
        made = await client.post(
            f"/projects/{world.general}/pages/from-template", json={"template_id": template}
        )
        assert made.status_code == 201, made.text
        body = await client.get(f"/pages/{made.json()['id']}/content")
        assert body.status_code == 200, body.text
        assert body.json()["text"] == "Keep this text."
        assert "userMention" not in body.text
        assert str(world.outsider.id) not in body.text


async def test_structure_only_preserves_headings_and_resets_checklists(world: World) -> None:
    source = await create(world.editor, world.general, "Planning")
    await store(
        source["id"], *markdown_blocks("## Heading\n\nExample body.\n\n- [x] Finished action")
    )
    editor = world.editor.client
    template = await save(world.editor, source, "Structure", structure_only=True)
    made = await editor.post(
        f"/projects/{world.general}/pages/from-template", json={"template_id": template}
    )
    assert made.status_code == 201, made.text
    body = (await editor.get(f"/pages/{made.json()['id']}/content")).json()
    assert body["text"] == "Heading"
    blocks = body["content"]["content"][0]["content"]
    assert blocks[-1]["content"][0]["type"] == "checkListItem"
    assert blocks[-1]["content"][0]["attrs"]["checked"] is False


async def test_template_preserves_columns_emptied_by_living_block_removal(world: World) -> None:
    source = await create(world.editor, world.general, "Digest and notes")
    living = paragraph()
    living["content"] = [{"type": "livingBlock", "attrs": {"ruleId": str(uuid.uuid4())}}]
    columns = {
        "type": "columnList",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {"type": "column", "attrs": {"width": 1.5}, "content": [living]},
            {"type": "column", "attrs": {"width": 0.5}, "content": [paragraph(t("Keep me"))]},
        ],
    }
    await store(source["id"], columns)
    template = await save(world.editor, source, "Columns")
    client = world.editor.client
    made = await client.post(
        f"/projects/{world.general}/pages/from-template", json={"template_id": template}
    )
    assert made.status_code == 201, made.text
    body = (await client.get(f"/pages/{made.json()['id']}/content")).json()
    [layout] = body["content"]["content"][0]["content"]
    assert layout["type"] == "columnList"
    left, right = layout["content"]
    assert (left["attrs"]["width"], right["attrs"]["width"]) == (1.5, 0.5)
    [blank] = left["content"]
    assert blank["type"] == "blockContainer"
    assert blank["content"][0]["type"] == "paragraph"
    assert not blank["content"][0].get("content")
    assert body["text"] == "Keep me"


async def test_built_in_page_template_is_created_in_selected_language(world: World) -> None:
    catalog = await world.editor.client.get(
        f"/workspaces/{world.acme}/page-templates", params={"language": "it"}
    )
    assert catalog.status_code == 200
    assert len(catalog.json()) == 8
    page = await world.editor.client.post(
        f"/projects/{world.general}/pages/from-template",
        json={"template_id": "meeting-notes", "language": "it"},
    )
    assert page.status_code == 201, page.text
    assert page.json()["title"] == "Verbale di riunione"
    body = (await world.editor.client.get(f"/pages/{page.json()['id']}/content")).json()
    assert "Ordine del giorno" in body["text"]


@pytest.mark.parametrize(
    ("preset", "language", "examples"),
    [
        ("issue-tracker", "it", True),
        ("meeting-notes", "en", False),
        ("decisions-log", "it", True),
        ("crm", "en", True),
        ("content-calendar", "it", True),
        ("okrs", "en", True),
    ],
)
async def test_presets_create_the_previewed_schema_views_and_disabled_automations(
    world: World, db: AsyncSession, preset: str, language: str, examples: bool
) -> None:
    project = world.general
    parent = await create(world.editor, project, "Parent")
    options = await world.editor.client.get(
        f"/workspaces/{world.acme}/database-presets", params={"language": language}
    )
    assert options.status_code == 200
    assert len(options.json()) == 6
    preview = next(item for item in options.json() if item["id"] == preset)
    response = await world.editor.client.post(
        f"/projects/{project}/databases/from-preset",
        json={
            "preset": preset,
            "language": language,
            "example_rows": examples,
            "parent_id": parent["id"],
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["title"] == preview["name"]
    assert created["parent_id"] == parent["id"]
    assert created["level_rank"] == parent["level_rank"]
    assert [(col["name"], col["type"]) for col in created["properties"]] == [
        (col["name"], col["type"]) for col in preview["properties"]
    ]
    assert [(view["name"], view["layout"]) for view in created["views"]] == [
        (view["name"], view["layout"]) for view in preview["views"]
    ]
    rules = list(
        await db.scalars(
            select(AutomationRule).where(AutomationRule.project_id == uuid.UUID(project))
        )
    )
    assert sorted(rule.name for rule in rules) == sorted(preview["suggestions"])
    assert all(not rule.enabled and rule.owner_id == world.editor.id for rule in rules)
    result = await run_query(world.editor, created)
    assert {row["title"] for row in result["rows"]} == (
        {row["title"] for row in preview["examples"]} if examples else set()
    )
    if preset == "meeting-notes":
        [rule] = rules
        yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
        meeting = await create_row(
            world.editor, created, values={rule.action["date_property"]: yesterday}
        )
        task = paragraph(t("Prepare slides "), person(world.editor))
        task["content"][0]["type"] = "checkListItem"
        await store(meeting["id"], task)
        enabled = await world.editor.client.patch(
            f"/automation-rules/{rule.id}", json={"enabled": True}
        )
        assert enabled.status_code == 200
        assert enabled.json()["next_run_at"]
        await engine.run_rule(rule_id=rule.id, trigger="schedule", key="due")
        await engine.run_rule(rule_id=rule.id, trigger="schedule", key="due")
        children = await world.editor.client.get(f"/pages/{meeting['id']}/children")
        assert [child["title"] for child in children.json()] == ["Prepare slides"]
        assert created["templates"][0]["name"] == "Meeting notes"
    if preset == "issue-tracker":
        assert (
            next(col for col in created["properties"] if col["type"] == "unique_id")["config"][
                "prefix"
            ]
            == "GENERAL"
        )
        [notification] = [rule for rule in rules if rule.action.get("operation") == "notify"]
        status = next(col for col in created["properties"] if col["name"] == "Stato")
        done = next(option for option in status["config"]["options"] if option["name"] == "Fatto")
        reporter = next(col for col in created["properties"] if col["name"] == "Segnalata da")
        assert notification.trigger == {
            "type": "property_changed",
            "property": status["id"],
            "to": done["id"],
        }
        assert notification.action["recipient_property"] == reporter["id"]
        listed = await world.editor.client.get(
            f"/workspaces/{world.acme}/automation-rules", params={"project_id": project}
        )
        assert listed.status_code == 200, listed.text
        assert {r["id"] for r in listed.json() if r["state"] == "disabled"} >= {
            str(r.id) for r in rules
        }
        enabled = await world.editor.client.patch(
            f"/automation-rules/{notification.id}", json={"enabled": True}
        )
        assert enabled.status_code == 200, enabled.text
        received = []

        async def observe(session, event):
            received.append(event.payload)

        events.subscribe(observe, actions=["automation.notify"])
        try:
            row = await create_row(
                world.editor,
                created,
                values={reporter["id"]: [str(world.editor.id), str(world.viewer.id)]},
            )
            await update_row(world.editor, row, {status["id"]: done["id"]})
            await run_jobs()
        finally:
            events.unsubscribe(observe)
        assert len(received) == 1
        assert received[0]["recipient_ids"] == [world.editor.id]
        notice = (
            await db.scalars(select(Notification).where(Notification.kind == "database_reminder"))
        ).one()
        assert notice.user_id == world.editor.id
        assert str(notice.source_id) == row["id"]
        [digest] = [rule for rule in rules if rule.action["type"] == "digest"]
        preview = await world.editor.client.post(f"/automation-rules/{digest.id}/dry-run", json={})
        assert preview.status_code == 200, preview.text
        assert "Fattura" in preview.text or "fattura" in preview.text
        assert "SSO" not in preview.text


async def make_preset(actor: Actor, project_id: str, preset: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/databases/from-preset", json={"preset": preset, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_okr_reminder_preview_combines_recipients_and_delivers_per_row(world, db):
    owner = world.owner
    database = await make_preset(owner, world.general, "okrs")
    rule = await db.scalar(
        select(AutomationRule).where(AutomationRule.action["operation"].astext == "notify")
    )
    prop = rule.action["recipient_property"]
    first = await create_row(owner, database, values={prop: [str(owner.id)]})
    second = await create_row(owner, database, values={prop: [str(world.editor.id)]})
    third = await create_row(owner, database, values={prop: [str(world.editor.id)]})
    await run_jobs()

    url = f"/automation-rules/{rule.id}"
    preview = await owner.client.post(f"{url}/dry-run", json={})
    assert preview.status_code == 200, preview.text
    assert sorted(preview.json()["recipient_ids"]) == sorted([str(owner.id), str(world.editor.id)])
    notices = select(Notification).where(Notification.kind == "database_reminder")
    assert not list(await db.scalars(notices))

    enabled = await owner.client.patch(url, json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    await engine.run_rule(rule_id=rule.id, trigger="schedule", key="weekly")
    assert {(str(notice.source_id), notice.user_id) for notice in await db.scalars(notices)} == {
        (first["id"], owner.id),
        (second["id"], world.editor.id),
        (third["id"], world.editor.id),
    }


async def test_preset_reminder_reaches_row_readers_with_required_two_step(world, db):
    await require_two_step(world)
    await enrol(world.editor)
    await enrol(world.viewer)
    database = await make_preset(world.owner, world.general, "issue-tracker")
    rule = await db.scalar(
        select(AutomationRule).where(AutomationRule.action["operation"].astext == "notify")
    )
    enabled = await world.owner.client.patch(f"/automation-rules/{rule.id}", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    row = await create_row(
        world.owner,
        database,
        level_rank=10,
        values={rule.action["recipient_property"]: [str(world.editor.id), str(world.viewer.id)]},
    )
    assert (await world.editor.client.get(f"/pages/{row['id']}")).status_code == 200
    assert (await world.viewer.client.get(f"/pages/{row['id']}")).status_code == 404
    await update_row(world.owner, row, {rule.trigger["property"]: rule.trigger["to"]})
    await run_jobs()
    [notice] = await db.scalars(
        select(Notification).where(Notification.kind == "database_reminder")
    )
    assert (notice.user_id, str(notice.source_id)) == (world.editor.id, row["id"])


async def test_moving_preset_database_rebinds_rules_and_flags_old_digest_destination(
    world, api, db
):
    owner = world.owner
    destination = await api.create_project(owner, world.acme, "Support")
    database = await make_preset(owner, world.general, "issue-tracker")
    rules = {
        rule.action["type"]: rule
        for rule in await db.scalars(select(AutomationRule))
        if rule.project_id == uuid.UUID(world.general)
    }
    reminder = rules["database_action"]
    digest = rules["digest"]
    reminder_url, digest_url = f"/automation-rules/{reminder.id}", f"/automation-rules/{digest.id}"
    old_digest_page = await create(owner, world.general, "Issue roundup")
    for url, changes in (
        (reminder_url, {}),
        (digest_url, {"action": {**digest.action, "page_id": old_digest_page["id"]}}),
    ):
        enabled = await owner.client.patch(url, json={"enabled": True, **changes})
        assert enabled.status_code == 200, enabled.text
    row = await create_row(
        owner, database, values={reminder.action["recipient_property"]: [str(owner.id)]}
    )

    moved = await owner.client.post(
        f"/pages/{database['id']}/move", json={"project_id": destination["id"], "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    url = f"/workspaces/{world.acme}/automation-rules"
    new_rules = await owner.client.get(url, params={"project_id": destination["id"]})
    assert new_rules.status_code == 200, new_rules.text
    by_id = {rule["id"]: rule for rule in new_rules.json()}
    assert by_id[str(reminder.id)]["state"] == "active"
    assert by_id[str(digest.id)]["pause_code"] == "database_moved"
    assert by_id[str(digest.id)]["state"] == "paused"
    previous = await owner.client.get(url, params={"project_id": world.general})
    assert {rule["id"] for rule in previous.json()}.isdisjoint({str(reminder.id), str(digest.id)})

    await update_row(owner, row, {reminder.trigger["property"]: reminder.trigger["to"]})
    await run_jobs()
    [notice] = await db.scalars(
        select(Notification).where(Notification.kind == "database_reminder")
    )
    assert str(notice.source_id) == row["id"]
    assert (await owner.client.post(f"{digest_url}/resume")).status_code == 409
    repaired = await owner.client.patch(
        digest_url, json={"action": {**digest.action, "page_id": None}}
    )
    assert repaired.status_code == 200, repaired.text
    resumed = await owner.client.post(f"{digest_url}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["state"] == "active"


@pytest.mark.parametrize("days_ago", [1, 4])
async def test_due_meeting_tasks_are_unique_across_completed_manual_runs(world, db, days_ago):
    editor = world.editor
    database = await make_preset(editor, world.general, "meeting-notes")
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.action["operation"].astext == "create_tasks_from_actions"
        )
    )
    prop = rule.action["date_property"]
    day = datetime.now(UTC).date()
    occurred = (day - timedelta(days=days_ago)).isoformat()
    meeting = await create_row(editor, database, values={prop: occurred})
    upcoming = await create_row(editor, database, values={prop: day.isoformat()})
    action = paragraph(t("Send the minutes "), person(editor))
    action["content"][0]["type"] = "checkListItem"
    await store(meeting["id"], action)
    await store(upcoming["id"], action)
    url = f"/automation-rules/{rule.id}"
    assert (await editor.client.patch(url, json={"enabled": True})).status_code == 200
    for _ in range(2):
        queued = await editor.client.post(f"{url}/run")
        assert queued.status_code == 202, queued.text
        assert queued.json()["queued"]
        await run_jobs()
    children = await editor.client.get(f"/pages/{meeting['id']}/children")
    [task] = children.json()
    assert task["title"] == "Send the minutes"
    [entry] = await db.scalars(select(AutomationMeetingTask))
    assert str(entry.meeting_row_id) == meeting["id"]
    assert entry.action_block_id == action["attrs"]["id"]
    assert str(entry.task_id) == task["id"]


async def test_first_preset_digest_preview_uses_database_confidentiality(world, db):
    owner = world.owner
    parent = await create(owner, world.general, "Confidential delivery", level_rank=20)
    database = await make_preset(owner, world.general, "issue-tracker", parent_id=parent["id"])
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.action["rows"]["database_id"].astext == database["id"]
        )
    )
    properties = {prop["name"]: prop for prop in database["properties"]}
    status, priority = properties["Status"], properties["Priority"]
    title = "Confidential open issue"
    await create_row(
        owner,
        database,
        title=title,
        values={
            status["id"]: status["config"]["options"][0]["id"],
            priority["id"]: priority["config"]["options"][0]["id"],
        },
    )
    url = f"/automation-rules/{rule.id}"
    preview = await owner.client.post(f"{url}/dry-run", json={})
    assert preview.status_code == 200, preview.text
    assert title in preview.text
    assert await db.scalar(select(AutomationPageBlock.page_id)) is None
    assert (await owner.client.patch(url, json={"enabled": True})).status_code == 200
    await engine.run_rule(rule_id=rule.id, trigger="manual", key="first")
    digest_id = await db.scalar(select(AutomationPageBlock.page_id))
    digest = await owner.client.get(f"/pages/{digest_id}")
    assert digest.json()["level_rank"] == database["level_rank"] == 20
    body = await owner.client.get(f"/pages/{digest_id}/content")
    assert title in body.text


async def test_mcp_creates_pages_and_databases_from_catalog(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        catalog = await ok(client, "list_page_templates", workspace_id=world.acme)
        assert any(item["id"] == "decision" for item in catalog.data["templates"])
        page = await ok(
            client, "create_page_from_template", project_id=world.general, template_id="decision"
        )
        assert page.data["page"]["title"] == "Decision document"
        database = await ok(
            client,
            "create_database_from_preset",
            project_id=world.general,
            preset="content-calendar",
            parent_id=page.data["page"]["id"],
        )
        assert any(view["layout"] == "calendar" for view in database.data["views"])


async def test_a_text_client_creates_a_page_from_a_template_and_writes_it_back(
    api: Api, world: World
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"], structured=False) as client:
        catalog = await ok(client, "list_page_templates", workspace_id=world.acme)
        assert re.search(r"^- .+ \[built_in\] id=decision", catalog.text, re.M), catalog.text
        page = await ok(
            client, "create_page_from_template", project_id=world.general, template_id="decision"
        )
        created = re.search(r"syna://page/(\S+) \(version (\d+)\)", page.text)
        assert created is not None, page.text
        await ok(
            client,
            "update_page",
            id=created[1],
            markdown="Decided.",
            base_version=int(created[2]),
        )


async def test_existing_preset_rules_survive_migration(world: World, db: AsyncSession):
    response = await world.editor.client.post(
        f"/projects/{world.general}/databases/from-preset", json={"preset": "issue-tracker"}
    )
    assert response.status_code == 201
    database_id = uuid.UUID(response.json()["id"])
    config = Config(BACKEND_DIR / "alembic.ini")
    await asyncio.to_thread(historical_downgrade, config, "a66bb5fed2b0")
    try:
        legacy = (
            await db.execute(
                text(
                    "SELECT id, trigger, action, filters FROM database_automations "
                    "WHERE database_id = :id"
                ),
                {"id": database_id},
            )
        ).all()
        assert len(legacy) == 2
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")
    records = {
        rule.id: rule
        for rule in await db.scalars(
            select(AutomationRule).where(AutomationRule.project_id == uuid.UUID(world.general))
        )
    }
    for id, trigger, action, filters in legacy:
        rule = records[id]
        assert not rule.enabled
        assert rule.owner_id == world.editor.id
        if action["type"] == "notify":
            assert rule.action["recipient_property"] == action["recipient_property"]
            assert rule.trigger == trigger
        else:
            assert rule.action["rows"] == {"database_id": str(database_id), "filters": filters}
            assert rule.trigger["weekday"] == trigger["weekday"]
        updated = await world.editor.client.patch(f"/automation-rules/{id}", json={"enabled": True})
        assert updated.status_code == 200, updated.text


async def test_crm_needs_admin_ownership_to_enable(world, db):
    await world.editor.client.post(
        f"/projects/{world.general}/databases/from-preset", json={"preset": "crm"}
    )
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.action["operation"].astext == "create_onboarding_project"
        )
    )
    url = f"/automation-rules/{rule.id}"
    for actor in (world.editor, world.admin):
        refused = await actor.client.patch(url, json={"enabled": True})
        assert refused.status_code == 422
        assert refused.json()["code"] == "automation_rule.admin_owner_required"
    taken = await world.admin.client.post(f"{url}/take-ownership")
    assert taken.status_code == 200, taken.text
    enabled = await world.editor.client.patch(url, json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"]


async def test_won_deal_keeps_its_onboarding_project_across_runs(world, db):
    admin = world.admin
    database = await make_preset(admin, world.general, "crm")
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.action["operation"].astext == "create_onboarding_project"
        )
    )
    deal = await create_row(admin, database, "New deal")
    await run_jobs()
    url = f"/automation-rules/{rule.id}"
    assert (await admin.client.patch(url, json={"enabled": True})).status_code == 200
    await update_row(admin, deal, {rule.trigger["property"]: rule.trigger["to"]})
    await run_jobs()
    [mapping] = await db.scalars(select(AutomationOnboardingProject))
    assert str(mapping.deal_row_id) == deal["id"]

    queued = await admin.client.post(f"{url}/run")
    assert queued.status_code == 202, queued.text
    await run_jobs()
    projects = await db.scalars(select(Project.id).where(Project.name == "Onboarding"))
    assert list(projects) == [mapping.project_id]
    assert list(await db.scalars(select(AutomationOnboardingProject.id))) == [mapping.id]


async def test_confidential_preset_rule_audit_follows_database(world, api, db):
    parent = await create(world.owner, world.general, level_rank=30)
    made = await world.owner.client.post(
        f"/projects/{world.general}/databases/from-preset",
        json={"preset": "issue-tracker", "parent_id": parent["id"]},
    )
    assert made.status_code == 201
    visible = await api.audit(world.owner, world.acme, action="automation_rule.create")
    ids = {
        entry["target_id"]
        for entry in visible
        if entry["metadata"].get("database_id") == made.json()["id"]
    }
    assert len(ids) == 2
    legacy = AuditEvent(
        action="automation_rule.create",
        target_type="automation_rule",
        target_id=next(iter(ids)),
        workspace_id=uuid.UUID(world.acme),
        outcome="success",
        details={"project_id": world.general},
    )
    db.add(legacy)
    await db.commit()
    visible = await api.audit(world.owner, world.acme, action="automation_rule.create")
    assert str(legacy.id) in {event["id"] for event in visible}
    limited = await api.audit(world.admin, world.acme, action="automation_rule.create")
    assert ids.isdisjoint(entry["target_id"] for entry in limited)
