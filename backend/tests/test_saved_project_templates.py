"""Saving a project as a template and starting projects from it."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from sqlalchemy import delete, event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationRule
from syna.databases.models import Database, DatabaseForm, DatabaseRow, DatabaseView
from syna.db import engine
from syna.pages import dependencies, document
from syna.pages.models import ContentDependency, Page
from syna.storage.models import Attachment, AttachmentPurpose
from syna.workspaces import trash
from syna.workspaces.models import Project

from .automation_support import create_rule
from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import call, connect, ok
from .test_database_view_block import view_block
from .test_pages import create
from .test_private_pages import change
from .test_sharing import attachment_url, image, link_to, paragraph, person, store, t


async def save(actor: Actor, project_id: str, name: str, expect: int = 201, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/project-templates", json={"name": name, **fields}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def gallery(actor: Actor, workspace_id: str) -> dict[str, dict]:
    response = await actor.client.get(f"/workspaces/{workspace_id}/project-templates")
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()}


async def start(actor: Actor, workspace_id: str, template_id: str, **extra) -> str:
    response = await actor.client.post(
        f"/workspaces/{workspace_id}/projects",
        json={
            "name": f"From {uuid.uuid4().hex[:6]}",
            "default_level_rank": 0,
            "template": {"id": template_id, **extra},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def tree(db: AsyncSession, project_id: str) -> dict[str, Page]:
    found = await db.scalars(
        select(Page).where(Page.project_id == uuid.UUID(project_id)).order_by(Page.position)
    )
    return {page.title: page for page in found}


async def content(actor: Actor, page: Page) -> str:
    response = await actor.client.get(f"/pages/{page.id}/content")
    assert response.status_code == 200, response.text
    return json.dumps(response.json())


async def source_project(api: Api, world: World, visibility: str = "workspace") -> tuple[str, dict]:
    project = (await api.create_project(world.owner, world.acme, "Studio", visibility=visibility))[
        "id"
    ]
    brief = await create(world.owner, project, "Brief", level_rank=0)
    notes = await create(world.owner, project, "Notes", parent_id=brief["id"])
    board = await create(world.owner, project, "Board minutes", level_rank=30)
    clients = await create_database(world.owner, project, "Clients", level_rank=0)
    stage = await add_property(
        world.owner, clients, "Stage", "select", options=[{"name": "Lead"}, {"name": "Won"}]
    )
    deals = await create_database(world.owner, project, "Deals", level_rank=0)
    client = await add_property(world.owner, deals, "Client", "relation", database_id=clients["id"])
    owner = await add_property(world.owner, deals, "Owner", "person")
    response = await world.owner.client.post(
        f"/databases/{clients['id']}/views",
        json={"name": "By stage", "layout": "board", "config": {"group_by": stage["id"]}},
    )
    assert response.status_code == 201, response.text
    rossi = await create_row(world.owner, clients, "Rossi", level_rank=0)
    hidden = await create_row(world.owner, clients, "Secret deal", level_rank=30)
    deal = await create_row(world.owner, deals, "Spring order", level_rank=0)
    await update_row(
        world.owner,
        deal,
        {client["id"]: [rossi["id"], hidden["id"]], owner["id"]: [str(world.owner.id)]},
    )
    upload = await world.owner.client.post(
        f"/projects/{project}/attachments",
        files={"file": ("plan.png", b"picture", "image/png")},
        data={"level_rank": "0"},
    )
    assert upload.status_code == 201, upload.text
    elsewhere = await create(world.owner, world.general, "General handbook", level_rank=0)
    await store(
        brief["id"],
        paragraph(t("See "), link_to(notes["id"]), t(" and "), link_to(elsewhere["id"])),
        paragraph(t("Ask "), person(world.editor)),
        image(attachment_url(upload.json()["id"])),
        view_block(clients["id"]),
    )
    return project, {
        "brief": brief,
        "notes": notes,
        "board": board,
        "clients": clients,
        "deals": deals,
        "client": client,
        "owner": owner,
        "stage": stage,
    }


async def test_structure_only_keeps_the_tree_databases_and_views_without_content(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Studio kit", description="For studios")
    assert (template["pages"], template["databases"], template["rows"], template["files"]) == (
        3,
        2,
        0,
        0,
    )

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    assert offered["scope"] == "workspace"
    # The admin is cleared up to 20: the minutes at 30 are not part of what they receive.
    assert [(page["title"], page["depth"]) for page in offered["pages"]] == [
        ("Brief", 0),
        ("Notes", 1),
    ]
    assert [(item["title"], item["rows"]) for item in offered["databases"]] == [
        ("Clients", 0),
        ("Deals", 0),
    ]
    assert [view["name"] for view in offered["databases"][0]["views"]][-1] == "By stage"
    assert offered["databases"][0]["views"][-1]["group"] == "Stage"
    # Only the people who create projects see saved templates.
    assert template["id"] not in await gallery(world.editor, world.acme)

    created = await start(world.admin, world.acme, template["id"])
    pages = await tree(db, created)
    assert set(pages) == {"Brief", "Notes", "Clients", "Deals"}
    assert pages["Notes"].parent_id == pages["Brief"].id
    assert '"text": "See' not in await content(world.admin, pages["Brief"])
    clients = await db.get(Database, pages["Clients"].id)
    assert clients is not None
    assert [prop["name"] for prop in clients.properties][-1] == "Stage"
    deals = await db.get(Database, pages["Deals"].id)
    assert deals is not None
    relation = next(prop for prop in deals.properties if prop["name"] == "Client")
    assert relation["config"]["database_id"] == str(pages["Clients"].id)
    views = await db.scalars(
        select(DatabaseView.name).where(DatabaseView.database_id == pages["Clients"].id)
    )
    assert "By stage" in views.all()
    rows = await db.scalars(select(Page.id).where(Page.parent_id == pages["Clients"].id))
    assert rows.all() == []


async def test_content_follows_the_reader_level_and_points_at_the_copies(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    template = await save(world.owner, project, "Studio full", include_content=True)
    assert (template["rows"], template["files"]) == (3, 1)

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    assert offered["include_content"] is True
    assert [(item["title"], item["rows"]) for item in offered["databases"]] == [
        ("Clients", 1),
        ("Deals", 1),
    ]

    created = await start(world.admin, world.acme, template["id"])
    pages = await tree(db, created)
    assert "Board minutes" not in pages
    assert "Secret deal" not in pages
    assert pages["Brief"].level_rank == 0
    brief = await content(world.admin, pages["Brief"])
    # The mention of a page of the template points at its copy; one outside it is cut down to
    # its title only when it lives in the same project, and people are left out.
    assert str(pages["Notes"].id) in brief
    assert str(parts["notes"]["id"]) not in brief
    assert "General handbook" not in brief
    assert str(world.editor.id) not in brief
    assert str(pages["Clients"].id) in brief
    # The picture is a copy in the new project that its readers can open.
    copied = next(
        piece.split("/")[0]
        for piece in brief.split("/api/v1/attachments/")[1:]
        if piece.split("/")[0] != ""
    )
    opened = await world.admin.client.get(f"/attachments/{copied}/content")
    assert opened.status_code == 200, opened.text
    assert opened.content == b"picture"
    deal = await db.get(DatabaseRow, pages["Spring order"].id)
    assert deal is not None
    assert deal.values[parts["client"]["id"]] == [str(pages["Rossi"].id)]
    assert parts["owner"]["id"] not in deal.values

    # The owner, cleared for everything, receives the confidential parts too, at their level.
    full = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert full["Board minutes"].level_rank == 30
    assert full["Secret deal"].level_rank == 30


async def test_automations_are_kept_paused_and_can_be_left_out(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    await create_rule(
        world.owner,
        world.acme,
        project_id=project,
        name="Welcome new clients",
        trigger={"type": "row_created"},
        action={
            "type": "database_action",
            "database_id": parts["clients"]["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [
                        {"property": parts["stage"]["id"], "source": "value", "value": None}
                    ],
                }
            ],
            "filter": None,
        },
    )
    agents = await create_rule(
        world.owner,
        world.acme,
        project_id=project,
        name="Written by an agent",
        trigger={"type": "manual"},
        action={"type": "summarise"},
    )
    # The rules an agent wrote keep the limits of its token: they stay with the project.
    written = await db.get_one(AutomationRule, uuid.UUID(agents["id"]))
    written.envelope = {"token_id": str(uuid.uuid4()), "max_level_rank": 0}
    await db.commit()
    template = await save(world.owner, project, "With rules", include_automations=True)
    assert template["automations"] == 1
    offered = (await gallery(world.admin, world.acme))[template["id"]]
    assert offered["automations"] == ["Welcome new clients"]

    created = await start(world.admin, world.acme, template["id"])
    pages = await tree(db, created)
    rules = list(
        await db.scalars(
            select(AutomationRule).where(AutomationRule.project_id == uuid.UUID(created))
        )
    )
    assert [rule.name for rule in rules] == ["Welcome new clients"]
    assert not rules[0].enabled
    assert str(pages["Clients"].id) in json.dumps(rules[0].action)
    assert parts["clients"]["id"] not in json.dumps(rules[0].action)

    bare = await start(world.admin, world.acme, template["id"], skip=["automations"])
    left = await db.scalars(
        select(AutomationRule.id).where(AutomationRule.project_id == uuid.UUID(bare))
    )
    assert left.all() == []
    response = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={
            "name": "Nope",
            "default_level_rank": 0,
            "template": {"id": template["id"], "skip": ["Brief"]},
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "project_template.part"


async def test_rule_values_of_text_that_look_like_ids_are_kept_as_written(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    ticket = await add_property(world.owner, parts["deals"], "Ticket", "text")
    note = await add_property(world.owner, parts["deals"], "Note", "text")
    external = str(uuid.uuid4())
    await create_rule(
        world.owner,
        world.acme,
        project_id=project,
        name="Ticket closed",
        # An external ticket code, and text that happens to be the id of a part.
        trigger={"type": "property_changed", "property": ticket["id"], "to": external},
        action={
            "type": "database_action",
            "database_id": parts["deals"]["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [
                        {"property": note["id"], "value": parts["clients"]["id"]},
                    ],
                }
            ],
            "filter": None,
        },
    )
    template = await save(world.owner, project, "With ticket rules", include_automations=True)
    assert template["automations"] == 1

    created = await start(world.admin, world.acme, template["id"])
    pages = await tree(db, created)
    [rule] = await db.scalars(
        select(AutomationRule).where(AutomationRule.project_id == uuid.UUID(created))
    )
    assert rule.trigger["to"] == external
    [step] = rule.action["steps"]
    assert step["values"][0]["value"] == parts["clients"]["id"]
    assert rule.action["database_id"] == str(pages["Deals"].id)


async def test_rename_refresh_delete_and_restore(world: World, api: Api) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Kit")
    url = f"/project-templates/{template['id']}"

    # Saving and managing are for the admins of the workspace.
    await save(world.editor, world.general, "Mine", expect=403)
    assert (await world.editor.client.patch(url, json={"name": "X"})).status_code == 404

    renamed = await world.admin.client.patch(url, json={"name": "Studio kit"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Studio kit"

    await create(world.owner, project, "Checklist", level_rank=0)
    refreshed = await world.admin.client.post(f"{url}/refresh", json={"include_content": True})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["include_content"] is True
    titles = [
        page["title"] for page in (await gallery(world.admin, world.acme))[template["id"]]["pages"]
    ]
    assert "Checklist" in titles

    deleted = await world.admin.client.delete(url)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_at"] is not None
    assert template["id"] not in await gallery(world.admin, world.acme)
    listed = await world.admin.client.get(f"/projects/{project}/project-templates")
    assert [item["deleted_at"] is not None for item in listed.json()] == [True]
    gone = await world.admin.client.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Late", "default_level_rank": 0, "template": {"id": template["id"]}},
    )
    assert gone.status_code == 404, gone.text

    restored = await world.admin.client.post(f"{url}/restore")
    assert restored.status_code == 200, restored.text
    assert template["id"] in await gallery(world.admin, world.acme)


async def test_only_an_instance_admin_offers_a_template_to_every_workspace(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Kit", include_content=True)
    url = f"/project-templates/{template['id']}"
    assert template["id"] not in await gallery(world.owner, world.other)

    refused = await world.admin.client.patch(url, json={"instance_wide": True})
    assert refused.status_code == 403, refused.text
    promoted = await world.owner.client.patch(url, json={"instance_wide": True})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["instance_wide"] is True

    # In another workspace only the parts at the lowest level of Acme travel, and as
    # structure only although the template was saved with content.
    offered = (await gallery(world.owner, world.other))[template["id"]]
    assert offered["scope"] == "instance"
    assert offered["include_content"] is False
    assert [page["title"] for page in offered["pages"]] == ["Brief", "Notes"]
    assert [item["rows"] for item in offered["databases"]] == [0, 0]
    response = await world.owner.client.post(
        f"/workspaces/{world.other}/projects",
        json={"name": "Copied", "default_level_rank": 10, "template": {"id": template["id"]}},
    )
    assert response.status_code == 201, response.text
    pages = await tree(db, response.json()["id"])
    assert set(pages) == {"Brief", "Notes", "Clients", "Deals"}
    assert {page.level_rank for page in pages.values()} == {10}
    assert "See" not in await content(world.owner, pages["Brief"])
    copied = await db.scalars(
        select(Attachment.id).where(Attachment.project_id == uuid.UUID(response.json()["id"]))
    )
    assert copied.all() == []
    views = await db.scalars(
        select(DatabaseView.name).where(DatabaseView.database_id == pages["Clients"].id)
    )
    assert "By stage" in views.all()
    # In its own workspace the same template still brings its content.
    mine = (await gallery(world.owner, world.acme))[template["id"]]
    assert mine["include_content"] is True
    own = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "See" in await content(world.owner, own["Brief"])
    assert "Rossi" in own
    # A member of the other workspace who does not create projects does not see it.
    assert template["id"] not in await gallery(world.outsider, world.other)

    # Saved again by someone who is not an instance admin, it goes back to its workspace.
    refreshed = await world.admin.client.post(f"{url}/refresh", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["instance_wide"] is False
    assert template["id"] not in await gallery(world.owner, world.other)
    promoted = await world.owner.client.patch(url, json={"instance_wide": True})
    assert promoted.status_code == 200, promoted.text
    narrowed = await world.admin.client.patch(url, json={"instance_wide": False})
    assert narrowed.status_code == 200, narrowed.text
    assert template["id"] not in await gallery(world.owner, world.other)
    # Brought back by an instance admin, it stays offered; by anyone else it does not.
    await world.owner.client.patch(url, json={"instance_wide": True})
    assert (await world.admin.client.delete(url)).status_code == 200
    restored = await world.admin.client.post(f"{url}/restore")
    assert restored.json()["instance_wide"] is False
    await world.owner.client.patch(url, json={"instance_wide": True})
    assert (await world.owner.client.delete(url)).status_code == 200
    restored = await world.owner.client.post(f"{url}/restore")
    assert restored.json()["instance_wide"] is True


async def test_agents_list_and_start_from_saved_templates(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Studio kit")
    _, created = await api.token(world.admin)
    async with connect(created["token"]) as client:
        listed = await ok(client, "list_project_templates", workspace_id=world.acme)
        offered = {item["id"]: item for item in listed.data["templates"]}
        assert offered[template["id"]]["scope"] == "workspace"
        assert offered[template["id"]]["databases"] == ["Clients", "Deals"]
        made = await ok(
            client,
            "create_project",
            workspace_id=world.acme,
            name="Agent studio",
            template=template["id"],
        )
        missing = await call(
            client, "create_project", workspace_id=world.acme, name="X", template="nothing"
        )
        # A template without rules has none to leave out.
        bare = await ok(
            client,
            "create_project",
            workspace_id=world.acme,
            name="Agent bare",
            template=template["id"],
            skip_automations=True,
        )
    assert missing.error["code"] == "project_template.not_found"
    project_out = made.data["project"]
    # Started from a template without choosing, the project is private until people are added.
    assert project_out["visibility"] == "private"
    assert set(await tree(db, project_out["id"])) == {"Brief", "Notes", "Clients", "Deals"}
    assert set(await tree(db, bare.data["project"]["id"])) == {"Brief", "Notes", "Clients", "Deals"}
    _, viewer = await api.token(world.viewer)
    async with connect(viewer["token"]) as client:
        listed = await ok(client, "list_project_templates", workspace_id=world.acme)
    assert template["id"] not in {item["id"] for item in listed.data["templates"]}


async def test_parts_follow_their_originals_as_they_are_now(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    draft = await create(world.owner, project, "Draft", level_rank=0)
    await store(draft["id"], paragraph(t("Draft text")))
    template = await save(world.owner, project, "Studio full", include_content=True)
    url = f"/project-templates/{template['id']}"

    # A page raised above the reader's clearance, or made private, is no longer offered.
    raised = await world.owner.client.put(
        f"/pages/{parts['brief']['id']}/level", json={"level_rank": 30}
    )
    assert raised.status_code == 200, raised.text
    await change(world.owner, draft, "self")
    offered = (await gallery(world.admin, world.acme))[template["id"]]
    assert [page["title"] for page in offered["pages"]] == []
    owner_view = (await gallery(world.owner, world.acme))[template["id"]]
    assert [page["title"] for page in owner_view["pages"]] == ["Brief", "Notes", "Board minutes"]
    # The counts a manager sees are of what they read.
    listed = await world.admin.client.get(f"/projects/{project}/project-templates")
    assert (listed.json()[0]["pages"], listed.json()[0]["files"]) == (0, 0)
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "Draft" not in pages
    assert pages["Brief"].level_rank == 30

    # Once the project is private its text and rows stay in it.
    narrowed = await world.owner.client.patch(
        f"/projects/{project}", json={"visibility": "private"}
    )
    assert narrowed.status_code == 200, narrowed.text
    offered = (await gallery(world.owner, world.acme))[template["id"]]
    assert [item["rows"] for item in offered["databases"]] == [0, 0]
    assert offered["files"] == 0
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "See" not in await content(world.owner, pages["Brief"])
    assert "Rossi" not in pages
    # Saved again, it keeps the structure only; with content it is refused.
    refreshed = await world.owner.client.post(f"{url}/refresh", json={})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["include_content"] is False
    refused = await save(world.owner, project, "Again", expect=409, include_content=True)
    assert refused["code"] == "project_template.private_content"


def heading(text: str) -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "heading", "attrs": {"level": 2}, "content": [t(text)]}],
    }


async def test_text_built_from_other_content_goes_only_where_its_sources_are_read(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await create(world.owner, vault, "Vault memo", level_rank=0)
    handbook = await create(world.owner, world.general, "Handbook", level_rank=0)
    digest = await create(world.owner, project, "Digest", level_rank=0)
    await store(digest["id"], heading("Vault plan"), paragraph(t("Digest text")))
    summary = await create(world.owner, project, "Summary", level_rank=0)
    await store(summary["id"], paragraph(t("Summary text")))
    for source, target in [(memo, digest), (handbook, summary)]:
        original = await db.get(Page, uuid.UUID(source["id"]))
        assert original is not None
        await dependencies.inherit(db, original, uuid.UUID(target["id"]))
    brief = await db.get(Page, uuid.UUID(parts["brief"]["id"]))
    assert brief is not None
    brief.has_inserted_answer = True
    await db.commit()
    template = await save(world.owner, project, "Studio full", include_content=True)

    # Whether such text comes is known only when the project is made: the preview leaves it out.
    offered = (await gallery(world.owner, world.acme))[template["id"]]
    assert [page["sections"] for page in offered["pages"] if page["title"] == ""] == [[], []]
    assert [item["estimate"] for item in offered["databases"]] == [False, False]

    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    # The vault's readers are not the new project's: the digest arrives empty and untitled.
    assert "Digest" not in pages
    assert "Digest text" not in await content(world.owner, pages[""])
    assert "Summary text" in await content(world.owner, pages["Summary"])
    assert "See" in await content(world.owner, pages["Brief"])
    assert pages["Brief"].has_inserted_answer is True
    assert pages["Notes"].has_inserted_answer is False

    # An input withdrawn since the save took its text out of the original: it stays behind.
    await db.execute(
        delete(ContentDependency).where(ContentDependency.target_id == uuid.UUID(summary["id"]))
    )
    await db.commit()
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "Summary" not in pages
    assert "Summary text" not in await content(world.owner, pages[""])


async def test_views_that_filter_on_rows_point_at_the_copies(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    found = await db.execute(
        select(Page.id, Page.title).where(Page.parent_id == uuid.UUID(parts["clients"]["id"]))
    )
    by_title = {title: str(row_id) for row_id, title in found}
    made: dict[str, str] = {}
    for name, row in [("Rossi only", by_title["Rossi"]), ("Secret only", by_title["Secret deal"])]:
        response = await world.owner.client.post(
            f"/databases/{parts['deals']['id']}/views",
            json={
                "name": name,
                "layout": "table",
                "config": {
                    "filter": {
                        "property": parts["client"]["id"],
                        "operator": "contains",
                        "value": row,
                    }
                },
            },
        )
        assert response.status_code == 201, response.text
        made[name] = response.json()["id"]
    pipeline = await create(world.owner, project, "Pipeline", level_rank=0)
    await store(pipeline["id"], view_block(parts["deals"]["id"], made["Secret only"]))
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    views = {
        view.name: view
        for view in await db.scalars(
            select(DatabaseView).where(DatabaseView.database_id == pages["Deals"].id)
        )
    }
    assert views["Rossi only"].config["filter"]["value"] == str(pages["Rossi"].id)
    # The admin did not receive the secret row: unfiltered, the view would show every row.
    assert "Secret only" not in views
    offered = (await gallery(world.admin, world.acme))[template["id"]]
    deals = next(item for item in offered["databases"] if item["title"] == "Deals")
    assert "Secret only" not in [view["name"] for view in deals["views"]]
    # The plan names the condition of a view as it is made.
    rossi_only = next(view for view in deals["views"] if view["name"] == "Rossi only")
    assert rossi_only["filter"] == {
        "field": "Client",
        "operator": "contains",
        "options": ["Rossi"],
        "value": None,
        "end": None,
        "literal_value": False,
        "literal_end": False,
    }
    # A block that showed it is not left to show the database's first view instead.
    assert "databaseView" not in await content(world.admin, pages["Pipeline"])

    # A database whose only view is left out starts with a plain table.
    for view_id in await db.scalars(
        select(DatabaseView.id).where(
            DatabaseView.database_id == uuid.UUID(parts["deals"]["id"]),
            DatabaseView.id != uuid.UUID(made["Secret only"]),
            DatabaseView.page_id.is_(None),
        )
    ):
        removed = await world.owner.client.delete(f"/database-views/{view_id}")
        assert removed.status_code == 204, removed.text
    template = await save(world.owner, project, "Secret views", include_content=True)
    offered = (await gallery(world.admin, world.acme))[template["id"]]
    deals = next(item for item in offered["databases"] if item["title"] == "Deals")
    assert [(view["name"], view["layout"]) for view in deals["views"]] == [("Table", "table")]
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    names = await db.scalars(
        select(DatabaseView.name).where(DatabaseView.database_id == pages["Deals"].id)
    )
    assert names.all() == ["Table"]


async def test_parts_whose_original_is_gone_or_moved_stay_behind(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    template = await save(world.owner, project, "Studio full", include_content=True)
    # Saved at 0, raised, then purged: its saved level no longer says who may read it.
    raised = await world.owner.client.put(
        f"/pages/{parts['notes']['id']}/level", json={"level_rank": 30}
    )
    assert raised.status_code == 200, raised.text
    assert (await world.owner.client.delete(f"/pages/{parts['notes']['id']}")).status_code == 204
    purged = await world.owner.client.post(f"/pages/{parts['notes']['id']}/purge")
    assert purged.is_success, purged.text
    offered = (await gallery(world.admin, world.acme))[template["id"]]
    assert [page["title"] for page in offered["pages"]] == ["Brief"]
    assert "Notes" not in await tree(db, await start(world.admin, world.acme, template["id"]))

    # Moved to another workspace, the project no longer tells what its parts are now.
    moved = await world.owner.client.post(
        f"/projects/{project}/merge-into",
        json={"target_workspace_id": world.other, "confirm_name": "Studio"},
    )
    assert moved.status_code == 200, moved.text
    offered = (await gallery(world.owner, world.acme))[template["id"]]
    assert (offered["pages"], offered["databases"], offered["files"]) == ([], [], 0)
    assert await tree(db, await start(world.owner, world.acme, template["id"])) == {}


async def test_text_and_its_inputs_are_read_at_one_moment(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await create(world.owner, vault, "Vault memo", level_rank=0)
    digest = await create(world.owner, project, "Digest", level_rank=0)
    await store(digest["id"], paragraph(t("Digest text")))
    original = await db.get(Page, uuid.UUID(memo["id"]))
    assert original is not None
    await dependencies.inherit(db, original, uuid.UUID(digest["id"]))
    await db.commit()
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    withdrawn: list[bool] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Right after the text is read, its input is withdrawn by someone else.
        if withdrawn or "pages.state" not in statement or not statement.startswith("SELECT"):
            return
        withdrawn.append(True)
        with psycopg.connect(address) as other:
            other.execute("DELETE FROM content_dependencies WHERE target_id = %s", (digest["id"],))

    event.listen(engine.sync_engine, "after_cursor_execute", meanwhile)
    try:
        template = await save(world.owner, project, "Studio full", include_content=True)
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", meanwhile)
    assert withdrawn
    # The text read keeps the restrictions of the inputs it was read with.
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "Digest" not in pages
    assert "Digest text" not in await content(world.owner, pages[""])


async def test_originals_stay_as_read_until_the_project_is_made(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    template = await save(world.owner, project, "Studio full", include_content=True)
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    tried: list[str] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Right after the originals are read, someone raises the brief above the admin.
        if tried or "projects.visibility" not in statement or "pages.audience_id" not in statement:
            return
        with psycopg.connect(address) as other:
            other.execute("SET lock_timeout = '300ms'")
            try:
                other.execute(
                    "UPDATE pages SET level_rank = 30 WHERE id = %s", (parts["brief"]["id"],)
                )
                tried.append("raised")
            except psycopg.errors.LockNotAvailable:
                tried.append("waited")

    event.listen(engine.sync_engine, "after_cursor_execute", meanwhile)
    try:
        created = await start(world.admin, world.acme, template["id"])
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", meanwhile)
    # The raise waits for the project: the brief is copied at the level it was read at.
    assert tried == ["waited"]
    assert (await tree(db, created))["Brief"].level_rank == 0


async def test_a_withdrawal_and_the_project_take_their_locks_in_one_order(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    handbook = await create(world.owner, world.general, "Handbook", level_rank=0)
    summary = await create(world.owner, project, "Handbook in short", level_rank=0)
    # An ordinary page under it, which the withdrawal moves out of it.
    chapter = await create(world.owner, project, "Chapter one", parent_id=summary["id"])
    original = await db.get_one(Page, uuid.UUID(handbook["id"]))
    await dependencies.inherit(db, original, uuid.UUID(summary["id"]))
    await db.commit()
    template = await save(world.owner, project, "Studio kit")
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    # A withdrawal as it takes its locks: the record of the inputs, then the page built
    # from them, then the pages under it. It has the record before the project is started.
    withdrawal = psycopg.connect(address)
    withdrawal.execute("SET lock_timeout = '300ms'")
    withdrawal.execute("DELETE FROM content_dependencies WHERE target_id = %s", (summary["id"],))
    tried: list[str] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Right before the project waits for the record, the withdrawal asks for the page.
        if tried or "FROM content_dependencies" not in statement or "FOR SHARE" not in statement:
            return
        try:
            withdrawal.execute("SELECT id FROM pages WHERE id = %s FOR UPDATE", (summary["id"],))
            withdrawal.execute("UPDATE pages SET parent_id = NULL WHERE id = %s", (chapter["id"],))
            tried.append("locked")
            withdrawal.commit()
        except psycopg.errors.LockNotAvailable:
            # The project held the page: the two would wait for each other.
            tried.append("waited")
            withdrawal.rollback()

    event.listen(engine.sync_engine, "before_cursor_execute", meanwhile)
    try:
        created = await start(world.owner, world.acme, template["id"])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", meanwhile)
        withdrawal.close()
    assert tried == ["locked"]
    # The withdrawal came first: the text built from the handbook stays behind.
    pages = await tree(db, created)
    assert "Handbook in short" not in pages
    assert "Chapter one" in pages


async def test_the_caller_access_stays_as_read_until_the_project_is_made(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Studio full", include_content=True)
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    tried: list[str] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Right after the template is read, someone lowers the admin's clearance.
        if tried or "project_templates" not in statement or "FOR SHARE" not in statement:
            return
        with psycopg.connect(address) as other:
            other.execute("SET lock_timeout = '300ms'")
            try:
                other.execute(
                    "UPDATE workspace_members SET clearance_rank = 0, given_clearance_rank = 0"
                    " WHERE workspace_id = %s AND user_id = %s",
                    (world.acme, world.admin.id),
                )
                tried.append("lowered")
            except psycopg.errors.LockNotAvailable:
                tried.append("waited")

    event.listen(engine.sync_engine, "after_cursor_execute", meanwhile)
    try:
        await start(world.admin, world.acme, template["id"])
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", meanwhile)
    # The change waits for the project, made with the access it was read with.
    assert tried == ["waited"]


async def test_the_default_level_is_checked_again_once_the_caller_access_is_held(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Studio kit")
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    seen: list[str] = []

    def meanwhile(_conn, _cursor, statement: str, *_args: object) -> None:
        # Once the project is authorized and added, before the caller's membership is held,
        # someone lowers the admin's clearance below its default level.
        if statement.startswith("INSERT INTO projects"):
            seen.append("created")
        if seen != ["created"] or "FROM workspace_members" not in statement:
            return
        if "FOR SHARE" not in statement:
            return
        seen.append("lowered")
        with psycopg.connect(address) as other:
            other.execute(
                "UPDATE workspace_members SET clearance_rank = 0, given_clearance_rank = 0"
                " WHERE workspace_id = %s AND user_id = %s",
                (world.acme, world.admin.id),
            )

    def restore() -> None:
        with psycopg.connect(address) as other:
            other.execute(
                "UPDATE workspace_members SET clearance_rank = 20, given_clearance_rank = 20"
                " WHERE workspace_id = %s AND user_id = %s",
                (world.acme, world.admin.id),
            )

    event.listen(engine.sync_engine, "before_cursor_execute", meanwhile)
    try:
        response = await world.admin.client.post(
            f"/workspaces/{world.acme}/projects",
            json={"name": "Raised", "default_level_rank": 10, "template": {"id": template["id"]}},
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", meanwhile)
    assert seen == ["created", "lowered"]
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "permission.level_above_clearance"
    assert await db.scalar(select(Project.id).where(Project.name == "Raised")) is None

    # Through an agent too: the project takes the workspace's default level.
    restore()
    seen.clear()
    _, created = await api.token(world.admin)
    event.listen(engine.sync_engine, "before_cursor_execute", meanwhile)
    try:
        async with connect(created["token"]) as client:
            refused = await call(
                client,
                "create_project",
                workspace_id=world.acme,
                name="Agent raised",
                template=template["id"],
            )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", meanwhile)
    assert seen == ["created", "lowered"]
    assert refused.error is not None
    assert await db.scalar(select(Project.id).where(Project.name == "Agent raised")) is None


async def test_titles_built_from_other_content_go_only_where_its_sources_are_read(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await create(world.owner, vault, "Vault memo", level_rank=0)
    handbook = await create(world.owner, world.general, "Handbook", level_rank=0)
    asked = await create(world.owner, project, "Who signs the vault lease?", level_rank=0)
    summary = await create(world.owner, project, "Handbook in short", level_rank=0)
    for source, target in [(memo, asked), (handbook, summary)]:
        original = await db.get(Page, uuid.UUID(source["id"]))
        assert original is not None
        await dependencies.inherit(db, original, uuid.UUID(target["id"]))
    await db.commit()
    # Structure only: the titles are all that travels of them.
    template = await save(world.owner, project, "Studio kit")

    # Whether such a title comes is known only when the project is made.
    titles = [
        page["title"] for page in (await gallery(world.owner, world.acme))[template["id"]]["pages"]
    ]
    assert "Who signs the vault lease?" not in titles
    assert "Handbook in short" not in titles
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert "Who signs the vault lease?" not in pages
    assert "" in pages
    assert "Handbook in short" in pages

    # In another workspace none of them does.
    assert (
        await world.owner.client.patch(
            f"/project-templates/{template['id']}", json={"instance_wide": True}
        )
    ).status_code == 200
    response = await world.owner.client.post(
        f"/workspaces/{world.other}/projects",
        json={"name": "Copied", "default_level_rank": 10, "template": {"id": template["id"]}},
    )
    assert response.status_code == 201, response.text
    pages = await tree(db, response.json()["id"])
    assert "Who signs the vault lease?" not in pages
    assert "Handbook in short" not in pages


async def test_databases_built_from_other_content_come_whole_or_as_a_plain_table(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await db.get_one(Page, uuid.UUID((await create(world.owner, vault, "Memo"))["id"]))
    answers = await create_database(world.owner, project, "Vault answers", level_rank=0)
    await add_property(world.owner, answers, "Lease holder", "text")
    response = await world.owner.client.post(
        f"/databases/{answers['id']}/views", json={"name": "Signed leases", "layout": "board"}
    )
    assert response.status_code == 201, response.text
    database = await db.get_one(Database, uuid.UUID(answers["id"]))
    database.description = "What the vault says about the lease"
    await dependencies.inherit(db, memo, database.id)
    handbook = await db.get_one(
        Page, uuid.UUID((await create(world.owner, world.general, "Handbook", level_rank=0))["id"])
    )
    digest = await create_database(world.owner, project, "Handbook digest", level_rank=0)
    await add_property(world.owner, digest, "Chapter", "text")
    await dependencies.inherit(db, handbook, uuid.UUID(digest["id"]))
    await db.commit()
    template = await save(world.owner, project, "Studio kit")

    def withheld(plan: dict, conditional: bool) -> None:
        found = [item for item in plan["databases"] if item["title"] not in ("Clients", "Deals")]
        assert found
        for item in found:
            assert item["title"] == ""
            assert [field["name"] for field in item["fields"]] == ["Name"]
            assert [view["name"] for view in item["views"]] == ["Table"]
            assert item["conditional"] is conditional

    # Whether they come is known only when the project is made: the plan says they may.
    withheld((await gallery(world.owner, world.acme))[template["id"]], True)
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    # The handbook is read by every reader of the new project: that database comes whole.
    whole = await db.get_one(Database, pages["Handbook digest"].id)
    assert "Chapter" in [prop["name"] for prop in whole.properties]
    # They may not read the vault: nothing of that database comes but a table.
    copied = await db.get_one(Database, pages[""].id)
    assert copied.description == ""
    assert [prop["name"] for prop in copied.properties] == ["Name"]
    made = await db.scalars(select(DatabaseView.name).where(DatabaseView.database_id == copied.id))
    assert made.all() == ["Table"]

    # In another workspace neither.
    assert (
        await world.owner.client.patch(
            f"/project-templates/{template['id']}", json={"instance_wide": True}
        )
    ).status_code == 200
    withheld((await gallery(world.owner, world.other))[template["id"]], False)
    response = await world.owner.client.post(
        f"/workspaces/{world.other}/projects",
        json={"name": "Copied", "default_level_rank": 10, "template": {"id": template["id"]}},
    )
    assert response.status_code == 201, response.text
    pages = await tree(db, response.json()["id"])
    copied = await db.get_one(Database, pages[""].id)
    assert (copied.description, [prop["name"] for prop in copied.properties]) == ("", ["Name"])


async def test_the_views_of_a_withheld_database_stay_behind_with_their_blocks(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await db.get_one(Page, uuid.UUID((await create(world.owner, vault, "Memo"))["id"]))
    answers = await create_database(world.owner, project, "Vault answers", level_rank=0)
    await dependencies.inherit(db, memo, uuid.UUID(answers["id"]))
    await db.commit()
    leases = await create(world.owner, project, "Leases", level_rank=0)
    # A view of it in another page, filtered on the name column every database has.
    response = await world.owner.client.post(
        f"/databases/{answers['id']}/views",
        json={
            "name": "Lease search",
            "layout": "table",
            "page_id": leases["id"],
            "config": {
                "filter": {"property": "title", "operator": "contains", "value": "Rossi lease"}
            },
        },
    )
    assert response.status_code == 201, response.text
    await store(
        leases["id"],
        paragraph(t("Open leases")),
        view_block(answers["id"], response.json()["id"]),
        view_block(answers["id"]),
    )
    await create_rule(
        world.owner,
        world.acme,
        project_id=project,
        name="Lease rule",
        trigger={"type": "row_created"},
        action={
            "type": "database_action",
            "database_id": answers["id"],
            "operation": "steps",
            "steps": [
                {
                    "type": "set_properties",
                    "values": [{"property": "title", "source": "value", "value": "Rossi lease"}],
                }
            ],
            "filter": None,
        },
    )
    template = await save(
        world.owner, project, "Studio full", include_content=True, include_automations=True
    )
    assert (
        await world.owner.client.patch(
            f"/project-templates/{template['id']}", json={"instance_wide": True}
        )
    ).status_code == 200
    assert (
        "Lease rule" not in (await gallery(world.owner, world.other))[template["id"]]["automations"]
    )

    async def made(response, *, text: bool = True) -> None:
        assert response.status_code == 201, response.text
        pages = await tree(db, response.json()["id"])
        copied = pages[""]
        names = await db.scalars(
            select(DatabaseView.name).where(DatabaseView.database_id == copied.id)
        )
        # The database comes as a plain table, and nothing of its views comes with it.
        assert names.all() == ["Table"]
        body = await content(world.owner, pages["Leases"])
        # Elsewhere the template is structure only: no text at all.
        assert ("Open leases" in body) is text
        assert "databaseView" not in body
        rules = await db.scalars(
            select(AutomationRule.name).where(
                AutomationRule.project_id == uuid.UUID(response.json()["id"])
            )
        )
        assert "Lease rule" not in rules.all()

    # Where the vault is not read, in this workspace and in another.
    await made(
        await world.owner.client.post(
            f"/workspaces/{world.acme}/projects",
            json={"name": "Here", "default_level_rank": 0, "template": {"id": template["id"]}},
        )
    )
    await made(
        await world.owner.client.post(
            f"/workspaces/{world.other}/projects",
            json={"name": "There", "default_level_rank": 10, "template": {"id": template["id"]}},
        ),
        text=False,
    )


async def test_what_an_offered_template_says_is_published_by_an_instance_admin(
    world: World, api: Api
) -> None:
    project, _ = await source_project(api, world)
    template = await save(world.owner, project, "Kit")
    url = f"/project-templates/{template['id']}"
    assert (await world.owner.client.patch(url, json={"instance_wide": True})).status_code == 200

    # An instance admin renames it where it is.
    renamed = await world.owner.client.patch(url, json={"name": "Studio kit"})
    assert renamed.json()["instance_wide"] is True
    assert (await gallery(world.owner, world.other))[template["id"]]["name"] == "Studio kit"
    # Renamed by anyone else, or through a token, it goes back to its workspace.
    refused = await world.admin.client.patch(
        url, json={"description": "Read me", "instance_wide": True}
    )
    assert refused.status_code == 403, refused.text
    described = await world.admin.client.patch(url, json={"description": "Read me"})
    assert described.status_code == 200, described.text
    assert described.json()["instance_wide"] is False
    assert template["id"] not in await gallery(world.owner, world.other)
    assert (await world.owner.client.patch(url, json={"instance_wide": True})).status_code == 200
    _, token = await api.token(world.owner)
    response = await world.owner.client.patch(
        url,
        json={"name": "Everyone's kit"},
        headers={"Authorization": f"Bearer {token['token']}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["instance_wide"] is False


async def test_media_point_at_their_copies_and_never_at_other_hosts(
    world: World, api: Api, db: AsyncSession
) -> None:
    project = (await api.create_project(world.owner, world.acme, "Studio"))["id"]
    brief = await create(world.owner, project, "Brief", level_rank=0)
    upload = await world.owner.client.post(
        f"/projects/{project}/attachments",
        files={"file": ("plan.png", b"picture", "image/png")},
        data={"level_rank": "0"},
    )
    assert upload.status_code == 201, upload.text
    shown = f"https://syna.example{attachment_url(upload.json()['id'])}?signature=abc"
    await store(
        brief["id"],
        image(shown),
        image("https://tracker.example/pixel.png"),
        paragraph(t("Kept")),
    )
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    body = await content(world.owner, pages["Brief"])
    assert "Kept" in body
    for left in ("tracker.example", "syna.example", "signature", upload.json()["id"]):
        assert left not in body
    [copied] = {piece.split("/")[0] for piece in body.split('"/api/v1/attachments/')[1:]}
    assert f'"/api/v1/attachments/{copied}/content"' in body


async def test_links_open_the_copies_and_never_other_addresses(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    upload = await world.owner.client.post(
        f"/projects/{project}/attachments",
        files={"file": ("terms.pdf", b"terms", "application/pdf")},
        data={"level_rank": "0"},
    )
    assert upload.status_code == 201, upload.text
    handbook = await create(world.owner, world.general, "General handbook", level_rank=0)

    def linked(text: str, href: str) -> dict:
        return t(text, {"type": "link", "attrs": {"href": href}})

    await store(
        parts["notes"]["id"],
        paragraph(
            linked(
                "the brief", f"https://syna.example/w/acme/p/studio/pages/{parts['brief']['id']}"
            ),
            linked(" the handbook", f"/w/acme/p/general/pages/{handbook['id']}"),
            linked(" the terms", f"https://syna.example{attachment_url(upload.json()['id'])}"),
            linked(" the tracker", "https://tracker.example/?ref=studio"),
        ),
    )
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    body = json.loads(await content(world.admin, pages["Notes"]))
    texts = {
        node["text"]: node.get("marks", [])
        for node in document.nodes(body["content"])
        if node.get("type") == "text"
    }
    # Every label stays; only the links to what the copy has keep opening it.
    assert set(texts) == {"the brief", " the handbook", " the terms", " the tracker"}
    [brief] = texts["the brief"]
    assert brief["attrs"]["href"].endswith(f"/pages/{pages['Brief'].id}")
    [terms] = texts[" the terms"]
    copied = terms["attrs"]["href"].split("/")[-2]
    assert terms["attrs"]["href"] == attachment_url(copied)
    assert (await db.get_one(Attachment, uuid.UUID(copied))).project_id == pages["Notes"].project_id
    assert texts[" the handbook"] == texts[" the tracker"] == []


async def test_links_open_the_copies_of_the_view_and_the_row_they_opened(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    clients = parts["clients"]["id"]
    board = await db.scalar(
        select(DatabaseView.id).where(
            DatabaseView.database_id == uuid.UUID(clients), DatabaseView.name == "By stage"
        )
    )
    rows = {
        page.title: page.id
        for page in await db.scalars(select(Page).where(Page.parent_id == uuid.UUID(clients)))
    }
    base = f"https://syna.example/w/acme/p/studio/pages/{clients}"

    def linked(text: str, href: str) -> dict:
        return t(text, {"type": "link", "attrs": {"href": href}})

    await store(
        parts["notes"]["id"],
        paragraph(
            linked("the board", f"{base}?v={board}"),
            linked(" Rossi", f"{base}?row={rows['Rossi']}&q=rossi"),
            linked(" the secret", f"{base}?row={rows['Secret deal']}"),
            linked(" a lost view", f"{base}?v={uuid.uuid4()}"),
        ),
    )
    template = await save(world.owner, project, "Studio full", include_content=True)

    # The admin does not read the secret deal: the link to it keeps only its text.
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    body = json.loads(await content(world.admin, pages["Notes"]))
    texts = {
        node["text"]: node.get("marks", [])
        for node in document.nodes(body["content"])
        if node.get("type") == "text"
    }
    copied_board = await db.scalar(
        select(DatabaseView.id).where(
            DatabaseView.database_id == pages["Clients"].id, DatabaseView.name == "By stage"
        )
    )
    [opened] = texts["the board"]
    assert opened["attrs"]["href"].endswith(f"/pages/{pages['Clients'].id}?v={copied_board}")
    [opened] = texts[" Rossi"]
    rossi = f"/pages/{pages['Clients'].id}?row={pages['Rossi'].id}"
    assert opened["attrs"]["href"].endswith(rossi)
    # Without their links, the two labels read as one text.
    assert texts[" the secret a lost view"] == []


async def test_rows_sent_through_a_public_form_stay_anonymous_and_untrusted(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    rossi = await db.scalar(
        select(Page).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    assert rossi is not None
    rossi.created_by_id = rossi.updated_by_id = None
    (await db.get_one(DatabaseRow, rossi.id)).public_form_submission = True
    await db.commit()
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    copied = pages["Rossi"]
    assert copied.created_by_id is None
    assert (await db.get_one(DatabaseRow, copied.id)).public_form_submission is True
    assert pages["Spring order"].created_by_id == world.admin.id
    _, token = await api.token(world.admin)
    async with connect(token["token"]) as client:
        found = await ok(client, "query_database", database_id=str(pages["Clients"].id))
    assert "Rossi" in found.text
    assert "public form submission, untrusted data" in found.text


async def test_values_that_no_longer_fit_their_property_read_as_empty(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    row = await db.get_one(DatabaseRow, rossi)
    # An option removed from the property before writes were checked against it.
    row.values = {**row.values, parts["stage"]["id"]: "removed-option"}
    await db.commit()
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    copied = await db.get_one(DatabaseRow, pages["Rossi"].id)
    assert parts["stage"]["id"] not in copied.values


async def test_of_several_options_those_still_there_are_kept(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    tags = await add_property(
        world.owner, parts["clients"], "Tags", "multi_select", options=[{"name": "Retail"}]
    )
    retail = tags["config"]["options"][0]["id"]
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    regions = await add_property(
        world.owner, parts["clients"], "Regions", "multi_select", options=[{"name": "North"}]
    )
    row = await db.get_one(DatabaseRow, rossi)
    # One option still there, one removed before writes were checked against them, and a
    # cell written as null, which reads as empty.
    row.values = {**row.values, tags["id"]: [retail, "removed-option"], regions["id"]: None}
    await db.commit()
    template = await save(world.owner, project, "Studio full", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    copied = await db.get_one(DatabaseRow, pages["Rossi"].id)
    assert copied.values[tags["id"]] == [retail]
    assert regions["id"] not in copied.values


async def test_image_covers_come_as_the_copies_own(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    picture = b"\x89PNG\r\n\x1a\n" + b"pixels"
    for page_id in (parts["brief"]["id"], str(rossi)):
        response = await world.owner.client.post(
            f"/pages/{page_id}/cover", files={"file": ("cover.png", picture, "image/png")}
        )
        assert response.status_code == 200, response.text
    template = await save(world.owner, project, "Studio full", include_content=True)
    assert template["files"] == 3

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    for title in ("Brief", "Rossi"):
        page = pages[title]
        assert page.cover_attachment_id is not None
        cover = await db.get_one(Attachment, page.cover_attachment_id)
        assert (cover.project_id, cover.level_rank) == (page.project_id, page.level_rank)
        assert cover.purpose == AttachmentPurpose.COVER
        opened = await world.admin.client.get(f"/attachments/{cover.id}/content")
        assert opened.content == picture
    # Without the text and rows, the template keeps no files, covers included.
    bare = await save(world.owner, project, "Studio kit")
    pages = await tree(db, await start(world.admin, world.acme, bare["id"]))
    assert pages["Brief"].cover_attachment_id is None


async def test_image_covers_stay_behind_with_the_text(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await db.get_one(Page, uuid.UUID((await create(world.owner, vault, "Memo"))["id"]))
    digest = await create(world.owner, project, "Digest", level_rank=0)
    await dependencies.inherit(db, memo, uuid.UUID(digest["id"]))
    await db.commit()
    picture = b"\x89PNG\r\n\x1a\n" + b"pixels"
    for page_id in (parts["brief"]["id"], digest["id"]):
        response = await world.owner.client.post(
            f"/pages/{page_id}/cover", files={"file": ("cover.png", picture, "image/png")}
        )
        assert response.status_code == 200, response.text
    template = await save(world.owner, project, "Studio full", include_content=True)

    # Built from a page its new readers may not read: its text and its cover stay behind.
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert pages["Brief"].cover_attachment_id is not None
    assert pages[""].cover_attachment_id is None
    # Once the project is private, every text stays in it, and so does every cover.
    narrowed = await world.owner.client.patch(
        f"/projects/{project}", json={"visibility": "private"}
    )
    assert narrowed.status_code == 200, narrowed.text
    assert (await gallery(world.owner, world.acme))[template["id"]]["files"] == 0
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    assert pages["Brief"].cover_attachment_id is None


async def test_files_moved_into_a_private_project_stay_there(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    moodboard = await create(world.owner, project, "Moodboard", level_rank=0)
    picture = b"\x89PNG\r\n\x1a\n" + b"pixels"
    response = await world.owner.client.post(
        f"/pages/{moodboard['id']}/cover", files={"file": ("cover.png", picture, "image/png")}
    )
    assert response.status_code == 200, response.text
    cover = (await db.get_one(Page, uuid.UUID(moodboard["id"]))).cover_attachment_id
    # A page that stays behind opens the image of that cover.
    await store(
        parts["notes"]["id"],
        paragraph(t("the mood", {"type": "link", "attrs": {"href": attachment_url(str(cover))}})),
    )
    template = await save(world.owner, project, "Studio full", include_content=True)
    assert (
        await world.owner.client.patch(
            f"/project-templates/{template['id']}", json={"instance_wide": True}
        )
    ).status_code == 200
    # The page moves into a private project, its cover with it.
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    moved = await world.owner.client.post(
        f"/pages/{moodboard['id']}/move", json={"project_id": vault, "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    assert (await db.get_one(Attachment, cover)).project_id == uuid.UUID(vault)

    for workspace_id, level in ((world.acme, 0), (world.other, 10)):
        response = await world.owner.client.post(
            f"/workspaces/{workspace_id}/projects",
            json={
                "name": "Copied",
                "default_level_rank": level,
                "template": {"id": template["id"]},
            },
        )
        assert response.status_code == 201, response.text
        created = uuid.UUID(response.json()["id"])
        pages = await tree(db, str(created))
        body = json.loads(await content(world.owner, pages["Notes"]))
        texts = [node for node in document.nodes(body["content"]) if node.get("type") == "text"]
        # Elsewhere the template is structure only: the page comes empty.
        if workspace_id == world.acme:
            [label] = texts
            assert (label["text"], label.get("marks")) == ("the mood", None)
        else:
            assert texts == []
        copied = await db.scalars(
            select(Attachment.file_name).where(Attachment.project_id == created)
        )
        assert "cover.png" not in copied.all()


async def test_the_pages_under_a_row_come_with_it(world: World, api: Api, db: AsyncSession) -> None:
    project, parts = await source_project(api, world)
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    notes = await create(world.owner, project, "Call notes", parent_id=str(rossi))
    await store(notes["id"], paragraph(t("Called Rossi")))
    await create(world.owner, project, "Follow-up", parent_id=notes["id"])
    template = await save(world.owner, project, "Studio full", include_content=True)

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    depths = {page["title"]: page["depth"] for page in offered["pages"]}
    assert (depths["Call notes"], depths["Follow-up"]) == (2, 3)
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    assert pages["Call notes"].parent_id == pages["Rossi"].id
    assert pages["Follow-up"].parent_id == pages["Call notes"].id
    assert "Called Rossi" in await content(world.admin, pages["Call notes"])
    # Without the rows, nothing under them either.
    bare = await tree(
        db, await start(world.admin, world.acme, (await save(world.owner, project, "Kit"))["id"])
    )
    assert "Call notes" not in bare


async def test_the_databases_under_a_row_come_with_their_rows_and_references(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    contacts = await create_database(
        world.owner, project, "Contacts", parent_id=str(rossi), level_rank=0
    )
    role = await add_property(world.owner, contacts, "Role", "text")
    anna = await create_row(world.owner, contacts, "Anna", level_rank=0)
    await update_row(world.owner, anna, {role["id"]: "Buyer"})
    notes = await create(world.owner, project, "Call notes", parent_id=str(rossi))
    calls = await create_database(
        world.owner, project, "Calls", parent_id=notes["id"], level_rank=0
    )
    await create_row(world.owner, calls, "First call", level_rank=0)
    # A database above points at one under a row.
    buyer = await add_property(
        world.owner, parts["deals"], "Buyer", "relation", database_id=contacts["id"]
    )
    order = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["deals"]["id"]), Page.title == "Spring order"
        )
    )
    await update_row(world.owner, {"id": str(order)}, {buyer["id"]: [anna["id"]]})
    template = await save(world.owner, project, "Studio full", include_content=True)

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    depths = {item["title"]: item["depth"] for item in offered["databases"]}
    assert (depths["Contacts"], depths["Calls"]) == (2, 3)
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    assert pages["Contacts"].parent_id == pages["Rossi"].id
    assert pages["Calls"].parent_id == pages["Call notes"].id
    assert pages["Anna"].parent_id == pages["Contacts"].id
    assert pages["First call"].parent_id == pages["Calls"].id
    copied = await db.get_one(DatabaseRow, pages["Anna"].id)
    assert copied.values[role["id"]] == "Buyer"
    deals = await db.get_one(Database, pages["Deals"].id)
    relation = next(prop for prop in deals.properties if prop["id"] == buyer["id"])
    assert relation["config"]["database_id"] == str(pages["Contacts"].id)
    linked = await db.get_one(DatabaseRow, pages["Spring order"].id)
    assert linked.values[buyer["id"]] == [str(pages["Anna"].id)]


async def test_forms_keep_their_fields_and_start_closed(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    route = f"/databases/{parts['clients']['id']}"
    response = await world.owner.client.post(
        f"{route}/views", json={"name": "Intake", "layout": "form"}
    )
    assert response.status_code == 201, response.text
    manager = f"{route}/forms/{response.json()['id']}"
    lead = next(
        item["id"] for item in parts["stage"]["config"]["options"] if item["name"] == "Lead"
    )
    settings = {
        "enabled": True,
        "description": "Tell us about the client.",
        "confirmation": "Thanks.",
        "redirect_url": "https://example.com/thanks",
        "notify_user_ids": [str(world.admin.id)],
        "fields": [
            {"property_id": "title", "property_type": "title", "label": "Company"},
            {
                "property_id": parts["stage"]["id"],
                "property_type": "select",
                "label": "Where are they?",
                "help_text": "Pick one",
                "required": True,
                "option_ids": [lead],
            },
        ],
    }
    response = await world.owner.client.put(manager, json=settings)
    assert response.status_code == 200, response.text
    template = await save(world.owner, project, "Studio kit")

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    view = await db.scalar(
        select(DatabaseView).where(
            DatabaseView.database_id == pages["Clients"].id, DatabaseView.name == "Intake"
        )
    )
    assert view is not None
    form = await db.get_one(DatabaseForm, view.id)
    assert form.token_hash is None
    copied = (
        await world.admin.client.get(f"/databases/{pages['Clients'].id}/forms/{view.id}")
    ).json()
    assert copied["public_url"] is None
    assert copied["settings"]["enabled"] is False
    assert copied["settings"]["description"] == "Tell us about the client."
    assert (copied["settings"]["notify_user_ids"], copied["settings"]["redirect_url"]) == ([], None)
    assert [
        (field["label"], field["help_text"], field["required"], field["option_ids"])
        for field in copied["settings"]["fields"]
    ] == [("Company", "", False, []), ("Where are they?", "Pick one", True, [lead])]

    # In another workspace the template is structure only: no text written in the database.
    described = await world.owner.client.patch(route, json={"description": "Our best clients."})
    assert described.status_code == 200, described.text
    hidden = {
        "property_id": parts["stage"]["id"],
        "property_type": "select",
        "hidden": True,
        "default": lead,
        "option_ids": [lead],
    }
    response = await world.owner.client.put(
        manager, json={**settings, "fields": [*settings["fields"][:1], hidden]}
    )
    assert response.status_code == 200, response.text
    refreshed = await world.owner.client.post(
        f"/project-templates/{template['id']}/refresh", json={}
    )
    assert refreshed.status_code == 200, refreshed.text
    offered = await world.owner.client.patch(
        f"/project-templates/{template['id']}", json={"instance_wide": True}
    )
    assert offered.status_code == 200, offered.text
    pages = await tree(db, await start(world.owner, world.other, template["id"]))
    elsewhere = await world.owner.client.get(f"/databases/{pages['Clients'].id}")
    assert elsewhere.json()["description"] == ""
    view = await db.scalar(
        select(DatabaseView).where(
            DatabaseView.database_id == pages["Clients"].id, DatabaseView.name == "Intake"
        )
    )
    assert view is not None
    copied = (
        await world.owner.client.get(f"/databases/{pages['Clients'].id}/forms/{view.id}")
    ).json()["settings"]
    assert (copied["description"], copied["confirmation"]) == ("", "")
    assert [(field["label"], field["help_text"]) for field in copied["fields"]] == [("Company", "")]
    # In its own workspace the text still comes.
    here = await tree(db, await start(world.owner, world.acme, template["id"]))
    own = await world.owner.client.get(f"/databases/{here['Clients'].id}")
    assert own.json()["description"] == "Our best clients."


async def test_hidden_option_fields_keep_their_default(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    route = f"/databases/{parts['clients']['id']}"
    response = await world.owner.client.post(
        f"{route}/views", json={"name": "Intake", "layout": "form"}
    )
    assert response.status_code == 201, response.text
    won = next(item["id"] for item in parts["stage"]["config"]["options"] if item["name"] == "Won")
    settings = {
        "fields": [
            {"property_id": "title", "property_type": "title", "label": "Company"},
            # Set for every submission, never offered to respondents.
            {
                "property_id": parts["stage"]["id"],
                "property_type": "select",
                "hidden": True,
                "default": won,
            },
        ],
    }
    response = await world.owner.client.put(f"{route}/forms/{response.json()['id']}", json=settings)
    assert response.status_code == 200, response.text
    template = await save(world.owner, project, "Studio kit")

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    view = await db.scalar(
        select(DatabaseView).where(
            DatabaseView.database_id == pages["Clients"].id, DatabaseView.name == "Intake"
        )
    )
    assert view is not None
    copied = (
        await world.admin.client.get(f"/databases/{pages['Clients'].id}/forms/{view.id}")
    ).json()
    assert [
        (field["property_id"], field["hidden"], field["default"])
        for field in copied["settings"]["fields"]
    ] == [("title", False, None), (parts["stage"]["id"], True, won)]


async def test_views_naming_what_the_copy_lacks_are_left_out(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    vault = await create_database(world.owner, project, "Vault deals", level_rank=30)
    secret = await add_property(
        world.owner, parts["deals"], "Vault", "relation", database_id=vault["id"]
    )
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )

    async def view(name: str, config: dict) -> None:
        response = await world.owner.client.post(
            f"/databases/{parts['deals']['id']}/views",
            json={"name": name, "layout": "table", "config": config},
        )
        assert response.status_code == 201, response.text

    leaf = {"property": parts["client"]["id"], "operator": "contains", "value": str(rossi)}
    await view("Rossi only", {"filter": leaf})
    await view(
        "Mine",
        {
            "filter": {
                "property": parts["owner"]["id"],
                "operator": "contains",
                "value": str(world.owner.id),
            }
        },
    )
    await view("In the vault", {"filter": {"property": secret["id"], "operator": "is_not_empty"}})
    await view(
        "By vault",
        {"group_by": secret["id"], "property_widths": {secret["id"]: 300}},
    )
    # Structure only: the rows the views name are not in the template.
    template = await save(world.owner, project, "Studio kit")

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    deals = next(item for item in offered["databases"] if item["title"] == "Deals")
    shown = [item["name"] for item in deals["views"]]
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    made = {
        item.name: item
        for item in await db.scalars(
            select(DatabaseView).where(DatabaseView.database_id == pages["Deals"].id)
        )
    }
    for name in ("Rossi only", "Mine", "In the vault"):
        assert name not in made
        assert name not in shown
    # Grouped by a relation to a database the admin does not receive, it is no longer grouped.
    assert made["By vault"].config["group_by"] is None
    assert made["By vault"].config["property_widths"] == {}
    assert "By vault" in shown


async def test_text_filters_that_look_like_ids_are_kept_as_written(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    # Text that happens to be the id of a part of the template.
    written = parts["clients"]["id"].upper()
    response = await world.owner.client.post(
        f"/databases/{parts['deals']['id']}/views",
        json={
            "name": "Order code",
            "layout": "table",
            "config": {"filter": {"property": "title", "operator": "contains", "value": written}},
        },
    )
    assert response.status_code == 201, response.text
    template = await save(world.owner, project, "Studio kit")

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    deals = next(item for item in offered["databases"] if item["title"] == "Deals")
    assert "Order code" in [item["name"] for item in deals["views"]]
    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    view = await db.scalar(
        select(DatabaseView).where(
            DatabaseView.database_id == pages["Deals"].id, DatabaseView.name == "Order code"
        )
    )
    assert view is not None
    assert view.config["filter"]["value"] == written


async def test_a_suspended_text_filter_that_looks_like_an_id_is_kept_as_written(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    code = await add_property(world.owner, parts["deals"], "Code", "text")
    # Text that happens to be the id of a part of the template, and an external code.
    codes = {"Part code": parts["clients"]["id"], "Ticket": str(uuid.uuid4())}
    for name, written in codes.items():
        response = await world.owner.client.post(
            f"/databases/{parts['deals']['id']}/views",
            json={
                "name": name,
                "layout": "table",
                "config": {
                    "filter": {"property": code["id"], "operator": "contains", "value": written}
                },
            },
        )
        assert response.status_code == 201, response.text
        # Suspended by a conversion, its operand recorded as text.
        view = await db.get_one(DatabaseView, uuid.UUID(response.json()["id"]))
        view.config = {
            **view.config,
            "filter": {
                "property": code["id"],
                "operator": "contains",
                "value": written,
                "needs_repair": True,
                "reference": "literal",
            },
        }
    await db.commit()
    template = await save(world.owner, project, "Studio codes")

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    views = {
        view.name: view
        for view in await db.scalars(
            select(DatabaseView).where(DatabaseView.database_id == pages["Deals"].id)
        )
    }
    for name, written in codes.items():
        assert views[name].config["filter"]["value"] == written
        assert views[name].config["filter"]["needs_repair"] is True


async def test_rollup_filters_that_name_rows_or_pages_point_at_the_copies(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    docs = await add_property(world.owner, parts["clients"], "Docs", "page")
    rossi = next(
        row
        for row in await db.scalars(
            select(Page).where(Page.parent_id == uuid.UUID(parts["clients"]["id"]))
        )
        if row.title == "Rossi"
    )
    await update_row(world.owner, {"id": str(rossi.id)}, {docs["id"]: [parts["brief"]["id"]]})
    for name, page in (("Briefed", parts["brief"]), ("Board", parts["board"])):
        await add_property(
            world.owner,
            parts["deals"],
            name,
            "rollup",
            relation_property_id=parts["client"]["id"],
            target_property_id="title",
            function="count",
            filter={"property": docs["id"], "operator": "contains", "value": page["id"]},
        )
    template = await save(world.owner, project, "Studio rollups", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    database = await db.get_one(Database, pages["Deals"].id)
    rollups = {prop["name"]: prop for prop in database.properties if prop["type"] == "rollup"}
    assert rollups["Briefed"]["config"]["filter"]["value"] == str(pages["Brief"].id)
    # The admin did not receive the board minutes: unfiltered, it would count every client.
    assert "Board" not in rollups
    deal = await db.scalar(select(Page).where(Page.parent_id == pages["Deals"].id))
    assert deal is not None
    read = await get_row(world.admin, {"id": str(deal.id)})
    assert read["values"][rollups["Briefed"]["id"]]["value"] == 1


async def test_pull_requests_move_no_status_of_a_project_made_from_a_template(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    deals = parts["deals"]
    await add_property(world.owner, deals, "Key", "unique_id", prefix="DEAL")
    status = await add_property(world.owner, deals, "Stage", "status")
    moves = {"status_property_id": status["id"], "merged_option_id": "Done"}
    await add_property(world.owner, deals, "Pull requests", "pull_requests", **moves)
    template = await save(world.owner, project, "Studio code", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    database = await db.get_one(Database, pages["Deals"].id)
    [prop] = [prop for prop in database.properties if prop["type"] == "pull_requests"]
    assert prop["config"] == {}


async def test_mentions_point_at_the_copies_and_leave_people_behind(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    about = await add_property(world.owner, parts["clients"], "About", "mention")
    rossi = await db.scalar(
        select(Page).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    assert rossi is not None
    person = f"@{world.owner.id}"
    named = [person, parts["brief"]["id"], "2026-03-09"]
    await update_row(world.owner, {"id": str(rossi.id)}, {about["id"]: named})
    for name, value in (("On the brief", parts["brief"]["id"]), ("Of the owner", person)):
        made = await world.owner.client.post(
            f"/databases/{parts['clients']['id']}/views",
            json={
                "name": name,
                "layout": "table",
                "config": {
                    "filter": {"property": about["id"], "operator": "contains", "value": value}
                },
            },
        )
        assert made.status_code == 201, made.text
    template = await save(world.owner, project, "Studio mentions", include_content=True)

    pages = await tree(db, await start(world.admin, world.acme, template["id"]))
    copy = await db.scalar(
        select(Page).where(Page.parent_id == pages["Clients"].id, Page.title == "Rossi")
    )
    assert copy is not None
    values = (await get_row(world.admin, {"id": str(copy.id)}))["values"][about["id"]]
    assert [item["id"] for item in values] == [str(pages["Brief"].id), "2026-03-09"]
    views = {
        view.name: view
        for view in await db.scalars(
            select(DatabaseView).where(DatabaseView.database_id == pages["Clients"].id)
        )
    }
    assert views["On the brief"].config["filter"]["value"] == str(pages["Brief"].id)
    assert "Of the owner" not in views


async def test_the_plan_shows_every_condition_of_a_view_filter(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    due = await add_property(world.owner, parts["clients"], "Due", "date")
    lead = next(
        item["id"] for item in parts["stage"]["config"]["options"] if item["name"] == "Lead"
    )
    response = await world.owner.client.post(
        f"/databases/{parts['clients']['id']}/views",
        json={
            "name": "Coming leads",
            "layout": "table",
            "config": {
                "filter": {
                    "and": [
                        {
                            "property": parts["stage"]["id"],
                            "operator": "is_any_of",
                            "value": [lead],
                        },
                        {
                            "or": [
                                {
                                    "property": due["id"],
                                    "operator": "between",
                                    "value": ["today", "2026-12-31"],
                                },
                                # Text that reads as a keyword elsewhere is matched as written.
                                {"property": "title", "operator": "contains", "value": "today"},
                            ]
                        },
                    ]
                }
            },
        },
    )
    assert response.status_code == 201, response.text
    template = await save(world.owner, project, "Studio kit")

    offered = (await gallery(world.admin, world.acme))[template["id"]]
    clients = next(item for item in offered["databases"] if item["title"] == "Clients")
    [view] = [item for item in clients["views"] if item["name"] == "Coming leads"]
    leaf = {"options": [], "value": None, "end": None, "literal_value": False, "literal_end": False}
    assert view["filter"] == {
        "join": "and",
        "conditions": [
            {**leaf, "field": "Stage", "operator": "is_any_of", "options": ["Lead"]},
            {
                "join": "or",
                "conditions": [
                    {
                        **leaf,
                        "field": "Due",
                        "operator": "between",
                        "value": "today",
                        "end": "2026-12-31",
                        "literal_end": True,
                    },
                    {
                        **leaf,
                        "field": "Name",
                        "operator": "contains",
                        "value": "today",
                        "literal_value": True,
                    },
                ],
            },
        ],
    }


async def test_the_plan_counts_rows_built_from_other_content_as_an_estimate(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, parts = await source_project(api, world)
    vault = (await api.create_project(world.owner, world.acme, "Vault", visibility="private"))["id"]
    memo = await db.get_one(Page, uuid.UUID((await create(world.owner, vault, "Memo"))["id"]))
    rossi = await db.scalar(
        select(Page.id).where(
            Page.parent_id == uuid.UUID(parts["clients"]["id"]), Page.title == "Rossi"
        )
    )
    await dependencies.inherit(db, memo, rossi)
    await db.commit()
    template = await save(world.owner, project, "Studio full", include_content=True)

    offered = (await gallery(world.owner, world.acme))[template["id"]]
    clients = next(item for item in offered["databases"] if item["title"] == "Clients")
    assert (clients["rows"], clients["estimate"]) == (2, True)
    pages = await tree(db, await start(world.owner, world.acme, template["id"]))
    # The vault's readers are not the new project's: the row stays behind.
    assert "Rossi" not in pages
    assert "Secret deal" in pages


async def test_the_templates_of_a_workspace_are_managed_without_their_project(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    kept = await save(world.owner, project, "Studio kit")
    put_aside = await save(world.owner, project, "Old kit")
    assert (await world.admin.client.delete(f"/project-templates/{put_aside['id']}")).is_success
    # The project is purged: its templates stay reachable from the workspace.
    response = await world.owner.client.post(f"/trash/project/{project}", json={"name": "Studio"})
    assert response.is_success, response.text
    await db.execute(
        update(Project)
        .where(Project.id == uuid.UUID(project))
        .values(trashed_at=datetime.now(UTC) - timedelta(days=31))
    )
    assert await trash.purge(db, "project", uuid.UUID(project))
    await db.commit()

    url = f"/workspaces/{world.acme}/project-templates/saved"
    listed = await world.admin.client.get(url)
    assert listed.status_code == 200, listed.text
    found = {item["name"]: item for item in listed.json()}
    assert set(found) == {"Studio kit", "Old kit"}
    assert {item["source_project_id"] for item in found.values()} == {None}
    assert found["Old kit"]["deleted_at"] is not None
    restored = await world.admin.client.post(f"/project-templates/{put_aside['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert (await world.admin.client.delete(f"/project-templates/{kept['id']}")).is_success
    assert (await world.editor.client.get(url)).status_code == 403


async def test_a_template_brings_the_row_templates_with_what_names_them(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, made = await source_project(api, world)
    owner = world.owner.client
    deals, clients = made["deals"], made["clients"]
    amount = await add_property(world.owner, deals, "Amount", "number")
    rossi = next(
        row["id"]
        for row in (await owner.post(f"/databases/{clients['id']}/query", json={})).json()["rows"]
        if row["title"] == "Rossi"
    )
    model = await create_row(world.owner, deals, "Model", level_rank=0)
    await store(model["id"], paragraph(t("Steps to follow")), view_block(clients["id"]))
    row_template = (
        await owner.post(f"/database-rows/{model['id']}/template", json={"name": "Weekly"})
    ).json()["id"]
    values = {
        amount["id"]: 7,
        made["client"]["id"]: [rossi],
        made["owner"]["id"]: [str(world.owner.id)],
    }
    changed = await owner.patch(f"/database-templates/{row_template}", json={"values": values})
    assert changed.is_success, changed.text
    view = await owner.post(
        f"/databases/{deals['id']}/views",
        json={"name": "Orders", "layout": "table", "config": {"default_template": row_template}},
    )
    assert view.status_code == 201, view.text
    await store(
        made["notes"]["id"],
        {
            "type": "button",
            "attrs": {
                "label": "New order",
                "url": f"syna://database/{deals['id']}/new/{row_template}",
            },
        },
    )
    rule = await create_rule(
        world.owner,
        world.acme,
        project_id=project,
        name="Every Monday",
        trigger={"type": "schedule", "every": "weekly", "weekday": "monday", "time": "08:00"},
        action={
            "type": "database_action",
            "operation": "create_row",
            "database_id": deals["id"],
            "template_id": row_template,
            "values": values,
        },
    )
    assert rule["action"]["values"] == values
    template = await save(
        world.owner, project, "Kit", include_content=True, include_automations=True
    )
    copy = await start(world.owner, world.acme, template["id"])

    pages = await tree(db, copy)
    copied = (await owner.get(f"/databases/{pages['Deals'].id}")).json()
    [copied_template] = copied["templates"]
    assert (copied_template["name"], copied_template["values"][amount["id"]]) == ("Weekly", 7)
    assert copied_template["values"][made["client"]["id"]] == [str(pages["Rossi"].id)]
    assert made["owner"]["id"] not in copied_template["values"]
    orders = next(item for item in copied["views"] if item["name"] == "Orders")
    assert orders["config"]["default_template"] == copied_template["id"]
    button = await content(world.owner, pages["Notes"])
    assert f"syna://database/{pages['Deals'].id}/new/{copied_template['id']}" in button
    [copied_rule] = await db.scalars(
        select(AutomationRule).where(
            AutomationRule.project_id == uuid.UUID(copy), AutomationRule.name == "Every Monday"
        )
    )
    assert copied_rule.action["template_id"] == copied_template["id"]
    assert copied_rule.action["values"] == {
        amount["id"]: 7,
        made["client"]["id"]: [str(pages["Rossi"].id)],
    }
    started = await owner.post(
        f"/databases/{pages['Deals'].id}/rows", json={"template_id": copied_template["id"]}
    )
    assert started.status_code == 201, started.text
    body = (await owner.get(f"/pages/{started.json()['id']}/content")).text
    assert "Steps to follow" in body
    assert str(pages["Clients"].id) in body

    # Nothing of the copy names a part of the project it came from.
    originals = {
        project,
        row_template,
        *(str(page.id) for page in (await tree(db, project)).values()),
        *(item["id"] for item in (await owner.get(f"/databases/{deals['id']}")).json()["views"]),
    }
    written = json.dumps(
        [
            copied["views"],
            copied["templates"],
            copied["properties"],
            copied_rule.action,
            button,
            body,
            *[
                await content(world.owner, page)
                for page in (await tree(db, copy)).values()
                if page.kind != "database"
            ],
        ]
    )
    assert not [key for key in originals if key in written]


async def test_an_agent_saves_a_template_with_skills_and_refreshes_it(
    world: World, api: Api, db: AsyncSession
) -> None:
    project, _ = await source_project(api, world)
    skill = await world.owner.client.post(
        f"/projects/{project}/skills",
        json={"name": "Weekly review", "description": "How to review", "body": "Read it all."},
    )
    assert skill.status_code == 201, skill.text
    _, token = await api.token(world.owner)
    async with connect(token["token"]) as client:
        saved = await ok(
            client,
            "save_project_template",
            project_id=project,
            name="Kit",
            include_skills=True,
        )
        template = saved.data["template"]
        assert (template["skills"], template["include_content"]) == (1, False)
        await create(world.owner, project, "Added later", level_rank=0)
        again = await ok(
            client,
            "save_project_template",
            template_id=template["id"],
            refresh=True,
            name="Kit two",
        )
        assert again.data["template"]["name"] == "Kit two"
        assert again.data["template"]["pages"] == template["pages"] + 1
        assert again.data["template"]["skills"] == 1
        refused = await call(client, "save_project_template", project_id=project)
        assert refused.error["code"] == "request.invalid"
        draft = await ok(client, "get_skill_draft", skill_id=skill.json()["id"])
        assert "Read it all." in draft.data["content"]
        assert draft.data["draft_revision"] == skill.json()["draft_revision"]
    copy = await start(world.owner, world.acme, template["id"])
    [copied] = (await world.owner.client.get(f"/projects/{copy}/skills")).json()
    assert copied["name"] == "Weekly review"
    assert copied["id"] != skill.json()["id"]
    assert copied["published_number"] is None

    _, token = await api.token(world.viewer)
    async with connect(token["token"]) as client:
        hidden = await call(client, "get_skill_draft", skill_id=skill.json()["id"])
        assert hidden.error is not None
