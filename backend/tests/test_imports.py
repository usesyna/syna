"""Notion and Obsidian imports: dry run, run, links, attachments, undo, safety and permissions."""

import asyncio
import io
import os
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.imports import archive as archive_module
from syna.imports import service, tasks
from syna.imports.archive import ArchiveRejected, Limits, read_archive
from syna.imports.models import Import, ImportState
from syna.pages.models import Page
from syna.storage import tasks as storage_tasks
from syna.storage.models import Attachment

from .conftest import Actor, Api, World, wait_for_waiters
from .database_support import create_database, create_row
from .database_support import titles as row_titles
from .documents import PNG, make_pdf, make_zip

WIKI = "0123456789abcdef0123456789abcdef"
ONBOARDING = "11111111111111111111111111111111"
TASKS = "22222222222222222222222222222222"
SHIP = "33333333333333333333333333333333"


def notion_export() -> bytes:
    home = f"Team Wiki {WIKI}"
    return make_zip(
        {
            f"{home}.md": (
                "# Team Wiki\n\n"
                "Welcome to the **wiki**.\n\n"
                f"- [Onboarding]({home.replace(' ', '%20')}/Onboarding%20{ONBOARDING}.md)\n"
                f"- [Tasks]({home.replace(' ', '%20')}/Tasks%20{TASKS}.csv)\n\n"
                f"![Org chart]({home.replace(' ', '%20')}/org.png)\n\n"
                "| Who | Role |\n|---|---|\n| Ada | Lead |\n\n"
                "> Be kind\n\n"
                "```sql\nselect 1;\n```\n\n"
                "See also [the old page](Gone%2044444444444444444444444444444444.md).\n"
            ),
            f"{home}/Onboarding {ONBOARDING}.md": (
                "# Onboarding\n\n"
                "- [ ] Get a laptop\n"
                f"- [x] Read the [wiki](../Team%20Wiki%20{WIKI}.md)\n\n"
                f"Mentioned: [Team Wiki](https://www.notion.so/acme/Team-Wiki-{WIKI})\n"
            ),
            f"{home}/org.png": PNG,
            f"{home}/Tasks {TASKS}.csv": "Name,Status\nShip,Done\n",
            f"{home}/Tasks {TASKS}_all.csv": "Name,Status\nShip,Done\nPlan,Todo\n",
            f"{home}/Tasks {TASKS}/Ship {SHIP}.md": "# Ship\n\nStatus: Done\n",
            f"{home}/handbook.pdf": make_pdf(["Handbook"]),
        }
    )


def obsidian_vault() -> bytes:
    return make_zip(
        {
            "Vault/.obsidian/app.json": "{}",
            "Vault/.obsidian/workspace.json": "{}",
            "Vault/Home.md": (
                "---\n"
                "title: Welcome home\n"
                "aliases: [Start]\n"
                "tags: [intro, team]\n"
                "owner: Ada\n"
                "---\n\n"
                "See [[Projects/Apollo]], [[Apollo|the moon project]] and [[Nowhere]].\n\n"
                "![[diagram.png]]\n\n"
                "![[Apollo]]\n\n"
                "![[spec.pdf]]\n"
            ),
            "Vault/Projects/Apollo.md": (
                "Back to [[Start]] and [[Home#Intro|home]].\n\n![](../attachments/diagram.png)\n"
            ),
            "Vault/attachments/diagram.png": PNG,
            "Vault/attachments/spec.pdf": make_pdf(["Spec"]),
            "Vault/attachments/loose.txt": "not linked anywhere",
            "Vault/Broken.md": "---\nkey: [unclosed\n---\nBody survives.\n",
        }
    )


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def analyze(
    actor: Actor, project_id: str, archive: bytes, name: str = "export.zip", **form: Any
):
    return await actor.client.post(
        f"/projects/{project_id}/imports",
        files={"file": (name, archive, "application/zip")},
        data={key: str(value) for key, value in form.items()},
    )


async def run_import(actor: Actor, project_id: str, archive: bytes, **form: Any) -> dict:
    """Analyze, confirm and run an import as the worker would; returns its final state."""
    analysis = await analyze(actor, project_id, archive, **form)
    assert analysis.status_code == 201, analysis.text
    import_id = analysis.json()["id"]
    confirmed = await actor.client.post(f"/imports/{import_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["state"] == "queued"
    await tasks.run.func(import_id=import_id)
    done = await actor.client.get(f"/imports/{import_id}")
    assert done.status_code == 200, done.text
    return {**done.json(), "dry_run": analysis.json()}


async def content(actor: Actor, page_id: str) -> dict:
    response = await actor.client.get(f"/pages/{page_id}/content")
    assert response.status_code == 200, response.text
    return response.json()


async def children(actor: Actor, page_id: str) -> dict[str, str]:
    response = await actor.client.get(f"/pages/{page_id}/children")
    return {page["title"]: page["id"] for page in response.json()}


def blocks(page_content: dict) -> list[dict]:
    return [
        container["content"][0] for container in page_content["content"]["content"][0]["content"]
    ]


def links(page_content: dict) -> dict[str, str]:
    found = {}

    def walk(node: dict) -> None:
        for mark in node.get("marks", []):
            if mark["type"] == "link":
                found[node["text"]] = mark["attrs"]["href"]
        for child in node.get("content", []):
            walk(child)

    walk(page_content["content"])
    return found


def counts(summary: dict) -> dict:
    keys = ("pages", "databases", "attachments", "attachment_bytes", "skipped", "degraded")
    return {key: summary[key] for key in keys}


# --- Notion -----------------------------------------------------------------


async def test_a_notion_export_becomes_a_page_tree_with_links_images_and_tables(
    world: World,
) -> None:
    result = await run_import(world.editor, world.general, notion_export())

    analysis = result["dry_run"]
    assert analysis["format"] == "notion"
    assert analysis["state"] == "analyzed"
    assert analysis["target"] == {"parent_page_id": None, "level_rank": 10, "audience": 3}
    assert analysis["analysis"]["pages"] == 6
    assert analysis["analysis"]["databases"] == 1
    assert analysis["analysis"]["attachments"] == 2
    assert analysis["duplicates"] == []
    assert result["state"] == "done", result["error"]
    assert result["progress"] is None
    # The dry run announced exactly what the run did.
    assert counts(result["report"]) == counts(analysis["analysis"])
    assert result["report"]["degraded"] == [
        {
            "path": f"Team Wiki {WIKI}.md",
            "reason": "Link to “Gone 44444444444444444444444444444444.md” kept as text: "
            "not in the export",
        }
    ]

    root_id = result["root_page_id"]
    roots = await world.editor.client.get(f"/projects/{world.general}/pages")
    assert [(page["title"], page["id"]) for page in roots.json()] == [("Notion import", root_id)]
    wiki_id = (await children(world.editor, root_id))["Team Wiki"]
    wiki_children = await children(world.editor, wiki_id)
    assert set(wiki_children) == {"Onboarding", "Tasks"}
    assert set(await children(world.editor, wiki_children["Tasks"])) == {"Ship", "Plan"}

    wiki = await content(world.editor, wiki_id)
    kinds = [block["type"] for block in blocks(wiki)]
    assert kinds[:2] == ["paragraph", "bulletListItem"]  # the title line is not repeated
    assert {"table", "quote", "codeBlock", "image"} <= set(kinds)
    wiki_links = links(wiki)
    assert wiki_links["Onboarding"] == f"/pages/{wiki_children['Onboarding']}"
    assert wiki_links["Tasks"] == f"/pages/{wiki_children['Tasks']}"
    assert "the old page" not in wiki_links
    assert wiki_links["handbook.pdf"].startswith("/api/v1/attachments/")
    image = next(block for block in blocks(wiki) if block["type"] == "image")
    assert image["attrs"]["name"] == "org.png"
    download = await world.editor.client.get(image["attrs"]["url"].removeprefix("/api/v1"))
    assert download.status_code == 200
    assert download.content == PNG
    assert download.headers["content-type"] == "image/png"

    onboarding = await content(world.editor, wiki_children["Onboarding"])
    checks = [block for block in blocks(onboarding) if block["type"] == "checkListItem"]
    assert [block["attrs"]["checked"] for block in checks] == [False, True]
    assert links(onboarding) == {"wiki": f"/pages/{wiki_id}", "Team Wiki": f"/pages/{wiki_id}"}

    tasks = await rows_by_title(world.editor, wiki_children["Tasks"])
    assert {title: values["Status"] for title, values in tasks.items()} == {
        "Ship": "Done",
        "Plan": "Todo",  # only in the _all export
    }

    created = {page["title"] for page in result["report"]["created"]}
    assert created == {"Notion import", "Team Wiki", "Onboarding", "Tasks", "Ship", "Plan"}


CLIENTS = "55555555555555555555555555555555"
ACME, ZETA = "66666666666666666666666666666666", "77777777777777777777777777777777"
JOBS = "88888888888888888888888888888888"
SITE, SITE_TWO, NOTES = "9" * 32, "a" * 32, "b" * 32


def notion_tables() -> bytes:
    """Two databases that link each other's rows, two rows of one title, and a sub-page."""
    clients, jobs = f"Clients {CLIENTS}", f"Jobs {JOBS}"
    acme = f"Acme ({clients.replace(' ', '%20')}/Acme%20{ACME}.md)"
    zeta = f"Zeta (https://www.notion.so/Zeta-{ZETA}?pvs=21)"
    site = f"Site ({jobs.replace(' ', '%20')}/Site%20{SITE}.md)"
    head = "Site name,Client,Due,Hours,Done,Status,Tags,Link,Notes"
    return make_zip(
        {
            f"{clients}.csv": f"Name,Jobs\nAcme,{site}\nZeta,\n",
            f"{clients}/Acme {ACME}.md": "# Acme\n\nJobs: Site\n\nOur first client.\n",
            f"{clients}/Zeta {ZETA}.md": "# Zeta\n",
            f"{jobs}.csv": f"{head}\n"
            f'Site,{acme},"March 5, 2026 10:00 AM",12.5,Yes,Open,"web, design",https://acme.test,'
            '"First: a line, and another"\n'
            f'Site,"{acme}, {zeta}","March 9, 2026",3,No,Open,web,,\n'
            "Print,,,,No,Closed,design,,\n",
            f"{jobs}/Site {SITE}.md": "# Site\n\nHours: 12.5\nStatus: Open\n\nThe first one.\n",
            f"{jobs}/Site {SITE_TWO}.md": "# Site\n\nHours: 3\nStatus: Open\n\nThe second one.\n",
            f"{jobs}/Site {SITE}/Notes {NOTES}.md": "# Notes\n\nBeside the row.\n",
        }
    )


async def rows_by_title(actor: Actor, database_id: str) -> dict[str, dict[str, Any]]:
    """The values of each row by the name of their property, options by name."""
    database = (await actor.client.get(f"/databases/{database_id}")).json()
    found = (await actor.client.post(f"/databases/{database_id}/query", json={})).json()["rows"]
    result: dict[str, dict[str, Any]] = {}
    for row in found:
        values = {"id": row["id"]}
        for prop in database["properties"]:
            names = {item["id"]: item["name"] for item in prop["config"].get("options", [])}
            value = row["values"].get(prop["id"])
            if names and isinstance(value, list):
                value = [names[item] for item in value]
            elif names and value is not None:
                value = names[value]
            values[prop["name"]] = value
        key = row["title"]
        while key in result:
            key += "+"
        result[key] = values
    return result


async def test_exported_databases_become_databases_with_types_and_relations(world: World) -> None:
    result = await run_import(world.editor, world.general, notion_tables())
    assert result["dry_run"]["analysis"]["databases"] == 2
    assert result["report"]["degraded"] == []
    top = await children(world.editor, result["root_page_id"])
    assert set(top) == {"Clients", "Jobs"}

    jobs = (await world.editor.client.get(f"/databases/{top['Jobs']}")).json()
    assert {prop["name"]: prop["type"] for prop in jobs["properties"]} == {
        "Site name": "title",
        "Client": "relation",
        "Due": "date",
        "Hours": "number",
        "Done": "checkbox",
        "Status": "select",
        "Tags": "multi_select",
        "Link": "url",
        "Notes": "text",
    }
    clients = await rows_by_title(world.editor, top["Clients"])
    rows = await rows_by_title(world.editor, top["Jobs"])
    first, second = rows["Site"], rows["Site+"]
    ids = [clients["Acme"]["id"], clients["Zeta"]["id"]]
    assert [item["id"] if isinstance(item, dict) else item for item in second["Client"]] == ids
    assert (first["Hours"], first["Done"], first["Tags"]) == (12.5, True, ["web", "design"])
    assert first["Due"]["start"] == "2026-03-05T10:00:00Z"  # the workspace is on UTC
    assert second["Due"]["start"] == "2026-03-09"
    assert first["Notes"] == "First: a line, and another"
    assert rows["Print"]["Status"] == "Closed"

    # Each row of the same title keeps its own page, without the values Notion repeats in it.
    texts = []
    for row in (first, second):
        page = await content(world.editor, row["id"])
        texts.append([block["content"][0]["text"] for block in blocks(page) if "content" in block])
    assert texts == [["The first one."], ["The second one."]]
    assert set(await children(world.editor, first["id"])) == {"Notes"}

    # Undoing the import takes the databases and their rows with it.
    undone = await world.editor.client.post(f"/imports/{result['id']}/undo")
    assert undone.status_code == 200, undone.text
    assert (await world.editor.client.get(f"/projects/{world.general}/pages")).json() == []


async def test_imported_images_follow_the_level_of_their_page(world: World) -> None:
    result = await run_import(world.admin, world.general, notion_export())
    wiki_id = (await children(world.admin, result["root_page_id"]))["Team Wiki"]
    image = next(
        block for block in blocks(await content(world.admin, wiki_id)) if block["type"] == "image"
    )
    url = image["attrs"]["url"].removeprefix("/api/v1")
    assert (await world.editor.client.get(url)).status_code == 200

    raised = await world.admin.client.put(f"/pages/{wiki_id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text

    assert (await world.editor.client.get(url)).status_code == 404
    assert (await world.admin.client.get(url)).status_code == 200


# --- Obsidian ---------------------------------------------------------------


async def test_an_obsidian_vault_keeps_wikilinks_embeds_and_front_matter(world: World) -> None:
    result = await run_import(world.editor, world.general, obsidian_vault(), name="vault.zip")

    assert result["format"] == "obsidian"
    assert result["state"] == "done", result["error"]
    report = result["report"]
    assert counts(report) == counts(result["dry_run"]["analysis"])
    assert {"path": ".obsidian", "reason": "Obsidian settings are not imported (2 files)"} in (
        report["skipped"]
    )
    reasons = {(issue["path"], issue["reason"]) for issue in report["degraded"]}
    assert ("Home.md", "Link to “Nowhere” kept as text: not in the export") in reasons
    assert ("Home.md", "Embedded note “Apollo” is shown as a link") in reasons
    assert ("Broken.md", "The front matter could not be read and was left out") in reasons

    root_id = result["root_page_id"]
    top = await children(world.editor, root_id)
    assert set(top) == {"Welcome home", "Projects", "attachments", "Broken"}
    apollo_id = (await children(world.editor, top["Projects"]))["Apollo"]
    home_id = top["Welcome home"]

    home = await content(world.editor, home_id)
    home_blocks = blocks(home)
    properties = home_blocks[0]
    assert properties["type"] == "table"
    rows = [
        [cell["content"][0]["content"][0]["text"] for cell in row["content"]]
        for row in properties["content"]
    ]
    assert rows == [
        ["Property", "Value"],
        ["Tags", "intro, team"],
        ["Aliases", "Start"],
        ["owner", "Ada"],
    ]
    home_links = links(home)
    assert home_links["Projects/Apollo"] == f"/pages/{apollo_id}"
    assert home_links["the moon project"] == f"/pages/{apollo_id}"
    assert home_links["Apollo"] == f"/pages/{apollo_id}"
    assert home_links["spec.pdf"].startswith("/api/v1/attachments/")
    assert "Nowhere" not in home_links
    assert [block["attrs"]["name"] for block in home_blocks if block["type"] == "image"] == [
        "diagram.png"
    ]

    apollo = await content(world.editor, apollo_id)
    assert links(apollo) == {"Start": f"/pages/{home_id}", "home": f"/pages/{home_id}"}
    [image] = [block for block in blocks(apollo) if block["type"] == "image"]
    home_image = next(block for block in home_blocks if block["type"] == "image")
    # Each page has its own copy, which follows that page.
    assert image["attrs"]["url"] != home_image["attrs"]["url"]

    # A file nobody links to is listed on the page of its folder.
    folder = await content(world.editor, top["attachments"])
    assert list(links(folder)) == ["loose.txt"]
    broken = await content(world.editor, top["Broken"])
    assert broken["text"] == "Body survives."


async def test_an_image_shared_by_two_pages_follows_each_page(
    world: World, db: AsyncSession
) -> None:
    vault = make_zip(
        {
            "Vault/A.md": "First ![[shared.png]]",
            "Vault/B.md": "Second ![[shared.png]]",
            "Vault/shared.png": PNG,
        }
    )
    result = await run_import(world.admin, world.general, vault, name="vault.zip")
    assert result["state"] == "done", result["error"]
    top = await children(world.admin, result["root_page_id"])

    async def image_url(page_id: str) -> str:
        [image] = [
            block
            for block in blocks(await content(world.admin, page_id))
            if block["type"] == "image"
        ]
        return image["attrs"]["url"].removeprefix("/api/v1")

    first, second = await image_url(top["A"]), await image_url(top["B"])

    async def status(actor: Actor, url: str) -> int:
        return (await actor.client.get(url)).status_code

    assert (await world.admin.client.delete(f"/pages/{top['A']}")).status_code == 204
    assert await status(world.editor, first) == 404
    assert await status(world.editor, second) == 200

    assert (await world.admin.client.post(f"/pages/{top['A']}/purge")).status_code == 204
    await db.rollback()
    await storage_tasks.purge.func()
    assert await status(world.admin, second) == 200
    assert (await world.admin.client.get(second.replace("/content", ""))).status_code == 200

    raised = await world.admin.client.put(f"/pages/{top['B']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert await status(world.editor, second) == 404
    assert await status(world.admin, second) == 200

    assert (await world.admin.client.post(f"/imports/{result['id']}/undo")).status_code == 200
    assert await status(world.admin, second) == 404
    restored = await world.admin.client.post(f"/pages/{result['root_page_id']}/restore")
    assert restored.status_code == 200, restored.text
    assert await status(world.admin, second) == 200


async def test_an_import_never_goes_inside_a_database(world: World) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    row = await create_row(world.editor, database, "Write the plan")

    for parent in (database, row):
        refused = await analyze(
            world.editor, world.general, notion_export(), parent_page_id=parent["id"]
        )
        assert refused.status_code == 409, refused.text
    analysis = await analyze(world.editor, world.general, notion_export())
    assert analysis.status_code == 201, analysis.text
    for parent in (database, row):
        moved = await world.editor.client.patch(
            f"/imports/{analysis.json()['id']}", json={"parent_page_id": parent["id"]}
        )
        assert moved.status_code == 409, moved.text

    # An export with a database of its own becomes doc pages, never rows of a database.
    result = await run_import(world.editor, world.general, notion_export())
    assert result["state"] == "done", result
    assert await row_titles(world.editor, database) == ["Write the plan"]


# --- Undo, duplicates, failures ---------------------------------------------


async def test_an_import_is_undone_as_a_whole_and_a_second_upload_is_flagged(
    world: World,
) -> None:
    first = await run_import(world.editor, world.general, notion_export())

    again = await analyze(world.editor, world.general, notion_export())
    assert again.status_code == 201
    [duplicate] = again.json()["duplicates"]
    assert duplicate["import_id"] == first["id"]
    assert duplicate["state"] == "done"
    assert first["undo_until"] is not None

    image_url = next(
        block["attrs"]["url"]
        for block in blocks(
            await content(
                world.editor, (await children(world.editor, first["root_page_id"]))["Team Wiki"]
            )
        )
        if block["type"] == "image"
    ).removeprefix("/api/v1")
    undone = await world.editor.client.post(f"/imports/{first['id']}/undo")
    assert undone.status_code == 200, undone.text
    assert undone.json()["state"] == "undone"
    assert undone.json()["undo_until"] is None

    root = await world.editor.client.get(f"/pages/{first['root_page_id']}")
    assert root.json()["trashed_at"] is not None
    assert (await world.editor.client.get(f"/projects/{world.general}/pages")).json() == []
    assert (await world.editor.client.get(image_url)).status_code == 404
    assert (await world.editor.client.post(f"/imports/{first['id']}/undo")).status_code == 409

    # Undone imports are no longer duplicates.
    third = await analyze(world.editor, world.general, notion_export())
    assert third.json()["duplicates"] == []

    restored = await world.editor.client.post(f"/pages/{first['root_page_id']}/restore")
    assert restored.status_code == 200
    assert (await world.editor.client.get(image_url)).status_code == 200


async def test_a_failed_run_leaves_nothing_and_can_be_started_again(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    analysis = await analyze(world.editor, world.general, notion_export())
    import_id = analysis.json()["id"]
    archive_key = await db.scalar(select(Attachment.storage_key))
    blob = storage_dir / archive_key
    saved = blob.read_bytes()
    blob.unlink()
    assert (await world.editor.client.post(f"/imports/{import_id}/confirm")).status_code == 200
    await tasks.run.func(import_id=import_id)

    failed = (await world.editor.client.get(f"/imports/{import_id}")).json()
    assert failed["state"] == "failed"
    assert failed["error"] == "The uploaded archive is gone: upload it again"
    assert (await world.editor.client.get(f"/projects/{world.general}/pages")).json() == []

    blob.write_bytes(saved)
    assert (await world.editor.client.post(f"/imports/{import_id}/confirm")).status_code == 200
    await tasks.run.func(import_id=import_id)
    done = (await world.editor.client.get(f"/imports/{import_id}")).json()
    assert done["state"] == "done"
    # The archive is removed once imported, by the purge job: blob first, then row.
    jobs = await db.scalar(
        text("SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'storage.purge'")
    )
    assert jobs == 1
    await db.rollback()
    await storage_tasks.purge.func()
    assert (
        await db.scalar(select(Attachment.id).where(Attachment.storage_key == archive_key)) is None
    )
    assert not blob.exists()
    # A run that is not queued does nothing.
    await tasks.run.func(import_id=import_id)
    assert (await world.editor.client.get(f"/imports/{import_id}")).json()["state"] == "done"


async def test_the_target_can_change_before_confirming_and_cancel_drops_the_archive(
    world: World, db: AsyncSession
) -> None:
    parent = await world.admin.client.post(
        f"/projects/{world.general}/pages", json={"title": "Imports", "kind": "doc"}
    )
    parent_id = parent.json()["id"]
    analysis = await analyze(world.admin, world.general, notion_export())
    import_id = analysis.json()["id"]

    moved = await world.admin.client.patch(
        f"/imports/{import_id}", json={"parent_page_id": parent_id, "level_rank": 20}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["target"] == {"parent_page_id": parent_id, "level_rank": 20, "audience": 2}
    archive_level = await db.scalar(select(Attachment.level_rank))
    assert archive_level == 20

    cancelled = await world.admin.client.post(f"/imports/{import_id}/cancel")
    assert cancelled.json()["state"] == "cancelled"
    await db.rollback()
    await storage_tasks.purge.func()
    assert await db.scalar(select(Attachment.id)) is None
    assert (await world.admin.client.post(f"/imports/{import_id}/confirm")).status_code == 409


async def test_a_new_parent_never_lowers_the_level_of_an_import(
    world: World, api: Api, db: AsyncSession
) -> None:
    public = await world.owner.client.post(
        f"/projects/{world.general}/pages",
        json={"title": "Public", "kind": "doc", "level_rank": 0},
    )
    restricted = await world.owner.client.post(
        f"/projects/{world.general}/pages",
        json={"title": "Restricted", "kind": "doc", "level_rank": 20},
    )
    analysis = await analyze(world.owner, world.general, notion_export(), level_rank=30)
    import_id = analysis.json()["id"]

    moved = await world.owner.client.patch(
        f"/imports/{import_id}", json={"parent_page_id": public.json()["id"]}
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["target"]["level_rank"] == 30
    assert moved.json()["target"]["audience"] == 1
    assert await db.scalar(select(Attachment.level_rank)) == 30
    listed = await world.viewer.client.get(f"/projects/{world.general}/attachments")
    assert listed.json() == []

    # A parent that requires more raises it; lowering is an explicit, recorded choice.
    low = await analyze(world.owner, world.general, obsidian_vault(), level_rank=10)
    raised = await world.owner.client.patch(
        f"/imports/{low.json()['id']}", json={"parent_page_id": restricted.json()["id"]}
    )
    assert raised.json()["target"]["level_rank"] == 20

    lowered = await world.owner.client.patch(f"/imports/{import_id}", json={"level_rank": 0})
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["target"] == {
        "parent_page_id": public.json()["id"],
        "level_rank": 0,
        "audience": 4,
    }
    [recorded, *_] = await api.audit(world.owner, world.acme, action="import.change_target")
    assert recorded["target_id"] == import_id
    assert recorded["metadata"]["from"] == 30
    assert recorded["metadata"]["to"] == 0
    assert recorded["metadata"]["gained_access"] == 3


async def test_lowering_an_import_needs_clearance_for_both_levels(world: World, api: Api) -> None:
    analysis = await analyze(world.admin, world.general, notion_export(), level_rank=20)
    import_id = analysis.json()["id"]
    capped, _ = await api.token(world.admin, max_level_rank=10)

    # The import is above the token's level: it does not exist for it.
    assert (await capped.patch(f"/imports/{import_id}", json={"level_rank": 0})).status_code == 404
    lowered = await world.admin.client.patch(f"/imports/{import_id}", json={"level_rank": 10})
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["target"]["level_rank"] == 10


async def test_confirming_checks_the_parent_as_it_is_now(world: World) -> None:
    parent = await world.admin.client.post(
        f"/projects/{world.general}/pages", json={"title": "Imports", "kind": "doc"}
    )
    parent_id = parent.json()["id"]
    analysis = await analyze(world.admin, world.general, notion_export(), parent_page_id=parent_id)
    import_id = analysis.json()["id"]
    assert analysis.json()["target"]["level_rank"] == 10

    raised = await world.admin.client.put(f"/pages/{parent_id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    refused = await world.admin.client.post(f"/imports/{import_id}/confirm")
    assert refused.status_code == 409
    assert (await world.admin.client.get(f"/imports/{import_id}")).json()["state"] == "analyzed"

    # Confirmed, then the parent goes to the trash before the run: nothing is created.
    assert (
        await world.admin.client.patch(f"/imports/{import_id}", json={"parent_page_id": parent_id})
    ).json()["target"]["level_rank"] == 20
    assert (await world.admin.client.post(f"/imports/{import_id}/confirm")).status_code == 200
    assert (await world.admin.client.delete(f"/pages/{parent_id}")).status_code in (200, 204)
    await tasks.run.func(import_id=import_id)
    failed = (await world.admin.client.get(f"/imports/{import_id}")).json()
    assert failed["state"] == "failed"
    assert failed["root_page_id"] is None


# --- Permissions ------------------------------------------------------------


async def test_earlier_imports_are_reported_only_to_who_may_open_them(
    world: World, api: Api
) -> None:
    restricted = await run_import(world.admin, world.general, notion_export(), level_rank=20)
    assert restricted["state"] == "done", restricted["error"]

    lower = await analyze(world.editor, world.general, notion_export())
    assert lower.status_code == 201, lower.text
    assert lower.json()["duplicates"] == []

    capped, _ = await api.token(world.admin, max_level_rank=10)
    through_token = await capped.post(
        f"/projects/{world.general}/imports",
        files={"file": ("export.zip", notion_export(), "application/zip")},
    )
    assert through_token.status_code == 201, through_token.text
    assert through_token.json()["duplicates"] == []
    listed = await capped.get(f"/projects/{world.general}/imports")
    assert [row["id"] for row in listed.json()] == [through_token.json()["id"]]

    own = await analyze(world.admin, world.general, notion_export())
    assert [row["import_id"] for row in own.json()["duplicates"]] == [restricted["id"]]


CONTENT_DERIVED = ("analysis", "report", "root_page_id")


async def test_the_report_is_shown_only_to_who_can_read_every_created_page(world: World) -> None:
    result = await run_import(world.editor, world.general, notion_export())
    assert result["details_hidden"] is False
    wiki_id = (await children(world.editor, result["root_page_id"]))["Team Wiki"]
    onboarding_id = (await children(world.editor, wiki_id))["Onboarding"]
    raised = await world.admin.client.put(f"/pages/{onboarding_id}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text

    seen = (await world.editor.client.get(f"/imports/{result['id']}")).json()
    assert seen["details_hidden"] is True
    assert {field: seen[field] for field in CONTENT_DERIVED} == dict.fromkeys(CONTENT_DERIVED)
    assert seen["state"] == "done"
    assert seen["finished_at"] == result["finished_at"]


async def test_an_import_raised_out_of_reach_keeps_only_its_state_and_dates(
    world: World, api: Api
) -> None:
    result = await run_import(world.admin, world.general, notion_export())
    assert result["target"]["level_rank"] == 10
    capped, _ = await api.token(world.admin, max_level_rank=10)
    raised = await world.admin.client.put(
        f"/pages/{result['root_page_id']}/level", json={"level_rank": 20}
    )
    assert raised.status_code == 200, raised.text

    seen = (await capped.get(f"/imports/{result['id']}")).json()
    assert seen["details_hidden"] is True
    assert {field: seen[field] for field in CONTENT_DERIVED} == dict.fromkeys(CONTENT_DERIVED)
    assert (seen["state"], seen["created_at"], seen["finished_at"], seen["undo_until"]) == (
        result["state"],
        result["created_at"],
        result["finished_at"],
        result["undo_until"],
    )
    assert (await capped.get(f"/projects/{world.general}/imports")).json() == [seen]
    # Cleared for every page, its creator sees it all.
    full = (await world.admin.client.get(f"/imports/{result['id']}")).json()
    assert full["details_hidden"] is False
    assert {field: full[field] for field in CONTENT_DERIVED} == {
        field: result[field] for field in CONTENT_DERIVED
    }


async def test_who_can_import_and_see_an_import(world: World) -> None:
    archive = notion_export()
    assert (await analyze(world.viewer, world.general, archive)).status_code == 403
    assert (await analyze(world.outsider, world.general, archive)).status_code == 404
    above = await analyze(world.editor, world.general, archive, level_rank=20)
    assert above.status_code == 403

    own = await analyze(world.editor, world.general, archive)
    import_id = own.json()["id"]
    for other in (world.admin, world.viewer, world.outsider):
        assert (await other.client.get(f"/imports/{import_id}")).status_code == 404
    listed = await world.editor.client.get(f"/projects/{world.general}/imports")
    assert [row["id"] for row in listed.json()] == [import_id]


# --- Safety -----------------------------------------------------------------


async def test_unsafe_entries_are_skipped_and_reported(world: World) -> None:
    archive = make_zip(
        {
            "Note.md": "Kept.",
            "../../etc/evil.md": "outside",
            "/absolute.md": "outside",
            "inner.zip": make_zip({"x.md": "nested"}),
        },
        symlinks={"link.md": "/etc/passwd"},
    )
    result = await run_import(world.editor, world.general, archive, format="obsidian")

    skipped = {issue["path"]: issue["reason"] for issue in result["report"]["skipped"]}
    assert skipped == {
        "../../etc/evil.md": "Unsafe path: it points outside the archive",
        "/absolute.md": "Unsafe path: it points outside the archive",
        "link.md": "Symbolic links are not imported",
        "inner.zip": "An archive inside the archive: import it on its own",
    }
    assert set(await children(world.editor, result["root_page_id"])) == {"Note"}


async def test_an_export_in_parts_is_opened_one_level_down(world: World) -> None:
    archive = make_zip(
        {
            "Export-Part-1.zip": make_zip({f"A {WIKI}.md": "# A\n\nFirst"}),
            "Export-Part-2.zip": make_zip({f"B {ONBOARDING}.md": "# B\n\nSecond"}),
        }
    )
    result = await run_import(world.editor, world.general, archive)

    assert result["format"] == "notion"
    assert set(await children(world.editor, result["root_page_id"])) == {"A", "B"}


def _bomb() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Note.md", b"\0" * (8 * 2**20))
    return out.getvalue()


@pytest.mark.parametrize(
    ("archive", "message", "code", "params"),
    [
        (b"not a zip at all", "This file is not a ZIP archive", "import.archive_not_zip", {}),
        (_bomb(), "compressed suspiciously", "import.archive_suspicious", {}),
        (
            make_zip({f"n{i}.md": "x" for i in range(6)}),
            "more than 5 files",
            "import.archive_too_many_files",
            {"max_files": 5},
        ),
        (
            make_zip({**{f"d{i}/": "" for i in range(2000)}, "Note.md": "x"}),
            "more than 5 files",
            "import.archive_too_many_files",
            {"max_files": 5},
        ),
        (
            make_zip(
                {
                    "Part-1.zip": make_zip({f"d{i}/": "" for i in range(3)}),
                    "Part-2.zip": make_zip({f"e{i}/": "" for i in range(3)}),
                }
            ),
            "more than 5 files",
            "import.archive_too_many_files",
            {"max_files": 5},
        ),
    ],
)
async def test_dangerous_archives_are_refused(
    world: World,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    archive: bytes,
    message: str,
    code: str,
    params: dict,
) -> None:
    monkeypatch.setattr(get_settings(), "import_max_files", 5)
    response = await analyze(world.editor, world.general, archive)

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert response.json()["code"] == code
    assert response.json()["params"] == params
    assert await db.scalar(select(Import.id)) is None
    assert await db.scalar(select(Attachment.id)) is None


async def test_an_archive_that_unpacks_too_large_is_refused_with_its_limit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "import_max_unpacked_mb", 1)
    archive = make_zip({"Note.md": "x" * 100, "big.bin": os.urandom(2 * 2**20)})

    response = await analyze(world.editor, world.general, archive)

    assert response.status_code == 422
    assert response.json()["code"] == "import.archive_too_large"
    assert response.json()["params"] == {"limit_mb": 1}


async def test_the_errors_of_an_import_have_stable_codes(
    world: World, api: Api, db: AsyncSession, storage_dir: Path
) -> None:
    async def code(response: Any, status: int) -> str:
        assert response.status_code == status, response.text
        return response.json()["code"]

    # The target.
    nowhere = await analyze(
        world.editor, world.general, notion_export(), parent_page_id=uuid.uuid4()
    )
    assert await code(nowhere, 404) == "import.parent_not_found"
    database = await create_database(world.editor, world.general, "Tasks")
    in_database = await analyze(
        world.editor, world.general, notion_export(), parent_page_id=database["id"]
    )
    assert await code(in_database, 409) == "import.parent_not_doc"
    parent = (
        await world.admin.client.post(
            f"/projects/{world.general}/pages", json={"title": "Board", "level_rank": 20}
        )
    ).json()
    below = await analyze(
        world.admin, world.general, notion_export(), parent_page_id=parent["id"], level_rank=10
    )
    assert await code(below, 409) == "import.level_below_parent"

    # The life of an import.
    analysis = await analyze(world.editor, world.general, notion_export())
    import_id = analysis.json()["id"]
    unknown = await world.editor.client.get(f"/imports/{uuid.uuid4()}")
    assert await code(unknown, 404) == "import.not_found"
    undo_early = await world.editor.client.post(f"/imports/{import_id}/undo")
    assert await code(undo_early, 409) == "import.cannot_undo"
    assert undo_early.json()["params"] == {"days": 7}
    confirmed = await world.editor.client.post(f"/imports/{import_id}/confirm")
    assert confirmed.status_code == 200
    again = await world.editor.client.post(f"/imports/{import_id}/confirm")
    assert await code(again, 409) == "import.already_started"
    retarget = await world.editor.client.patch(f"/imports/{import_id}", json={"level_rank": 10})
    assert await code(retarget, 409) == "import.target_locked"
    cancel = await world.editor.client.post(f"/imports/{import_id}/cancel")
    assert await code(cancel, 409) == "import.cannot_cancel"

    # An archive that is gone.
    other = (await analyze(world.editor, world.general, notion_export())).json()["id"]
    await db.execute(update(Import).where(Import.id == uuid.UUID(other)).values(archive_id=None))
    await db.commit()
    gone = await world.editor.client.post(f"/imports/{other}/confirm")
    assert await code(gone, 409) == "import.archive_gone"

    # Pages that were removed after the import ran.
    result = await run_import(world.editor, world.general, notion_export())
    assert (await world.admin.client.delete(f"/pages/{result['root_page_id']}")).status_code == 204
    assert (
        await world.admin.client.post(f"/pages/{result['root_page_id']}/purge")
    ).status_code == 204
    lost = await world.editor.client.post(f"/imports/{result['id']}/undo")
    assert await code(lost, 409) == "import.pages_unreachable"


def test_the_table_of_contents_is_bounded_before_the_archive_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    many = make_zip({f"d{i}/": "" for i in range(50)})
    long_names = make_zip({f"{'n' * 2000}{i}.md": "x" for i in range(3)})

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the archive was opened")

    monkeypatch.setattr(archive_module.zipfile, "ZipFile", refuse)
    with pytest.raises(ArchiveRejected, match="more than 5 files"):
        read_archive(many, Limits(max_files=5, max_unpacked_bytes=2**20))
    with pytest.raises(ArchiveRejected, match="list of files is too large"):
        read_archive(long_names, Limits(max_files=5, max_unpacked_bytes=2**20))


def test_entries_with_a_very_long_path_are_skipped() -> None:
    name = "n" * 2000 + ".md"
    result = read_archive(
        make_zip({name: "x", "Note.md": "y"}), Limits(max_files=10, max_unpacked_bytes=2**20)
    )

    assert list(result.entries) == ["Note.md"]
    [issue] = result.skipped
    assert issue.reason == "The path is too long"
    assert len(issue.path) <= 256


async def test_an_archive_over_the_size_limit_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "import_max_mb", 1)
    archive = make_zip({"big.png": PNG + os.urandom(1_100_000)})

    response = await analyze(world.editor, world.general, archive)

    assert response.status_code == 413, response.text


async def test_copies_of_a_widely_linked_file_count_against_the_unpacked_limit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "import_max_unpacked_mb", 1)
    picture = PNG + os.urandom(300_000)
    vault = make_zip(
        {**{f"Note {i}.md": "![[picture.png]]" for i in range(4)}, "picture.png": picture}
    )

    response = await analyze(world.editor, world.general, vault)

    assert response.status_code == 422
    assert "would store more than 1 MB" in response.json()["detail"]


async def test_unpacked_size_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "import_max_unpacked_mb", 1)
    archive = make_zip({"a.md": uuid.uuid4().hex * 70_000})

    response = await analyze(world.editor, world.general, archive)

    assert response.status_code == 422
    assert "unpacks to more than 1 MB" in response.json()["detail"]


# --- Concurrent transitions -------------------------------------------------


async def _hold(db: AsyncSession, import_id: str) -> None:
    await db.execute(select(Import.id).where(Import.id == uuid.UUID(import_id)).with_for_update())


async def test_confirm_and_cancel_at_the_same_time_have_one_outcome(
    world: World, db: AsyncSession
) -> None:
    import_id = (await analyze(world.editor, world.general, notion_export())).json()["id"]
    await _hold(db, import_id)

    confirming = asyncio.create_task(world.editor.client.post(f"/imports/{import_id}/confirm"))
    await wait_for_waiters(1)
    cancelling = asyncio.create_task(world.editor.client.post(f"/imports/{import_id}/cancel"))
    await wait_for_waiters(2)
    await db.commit()

    assert (await confirming).status_code == 200
    assert (await cancelling).status_code == 409
    row = await db.get(Import, uuid.UUID(import_id), populate_existing=True)
    assert row.state is ImportState.QUEUED
    archive = await db.get(Attachment, row.archive_id)
    assert archive is not None
    assert archive.trashed_at is None


async def test_a_target_change_waiting_for_a_confirmation_is_refused(
    world: World, db: AsyncSession
) -> None:
    import_id = (await analyze(world.admin, world.general, notion_export())).json()["id"]
    await _hold(db, import_id)

    confirming = asyncio.create_task(world.admin.client.post(f"/imports/{import_id}/confirm"))
    await wait_for_waiters(1)
    changing = asyncio.create_task(
        world.admin.client.patch(f"/imports/{import_id}", json={"level_rank": 20})
    )
    await wait_for_waiters(2)
    await db.commit()

    confirmed = await confirming
    assert confirmed.status_code == 200
    assert confirmed.json()["target"]["level_rank"] == 10
    assert (await changing).status_code == 409
    row = await db.get(Import, uuid.UUID(import_id), populate_existing=True)
    assert row.level_rank == 10
    assert await db.scalar(select(Attachment.level_rank)) == 10


async def test_a_run_stops_when_its_import_was_cancelled_meanwhile(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, storage_dir: Path
) -> None:
    import_id = (await analyze(world.editor, world.general, notion_export())).json()["id"]
    assert (await world.editor.client.post(f"/imports/{import_id}/confirm")).status_code == 200
    reached, release = asyncio.Event(), asyncio.Event()
    progress = service._progress

    async def pausing(import_id: uuid.UUID, step: str, done: int, total: int) -> None:
        await progress(import_id, step, done, total)
        if step == "attachments" and done == 0:
            reached.set()
            await release.wait()

    monkeypatch.setattr(service, "_progress", pausing)
    run = asyncio.create_task(tasks.run.func(import_id=import_id))
    await asyncio.wait_for(reached.wait(), 5)

    # While it runs, the import cannot be cancelled...
    refused = await world.editor.client.post(f"/imports/{import_id}/cancel")
    assert refused.status_code == 409
    assert (await world.editor.client.get(f"/imports/{import_id}")).json()["state"] == "running"
    # ...and a run that finds it cancelled all the same keeps nothing.
    await db.execute(
        update(Import).where(Import.id == uuid.UUID(import_id)).values(state=ImportState.CANCELLED)
    )
    await db.commit()
    release.set()
    await run

    row = await db.get(Import, uuid.UUID(import_id), populate_existing=True)
    assert row.state is ImportState.CANCELLED
    assert row.root_page_id is None
    assert await db.scalar(select(Page.id)) is None
    assert await db.scalar(select(Attachment.id).where(Attachment.id != row.archive_id)) is None
    stored = await asyncio.to_thread(lambda: [p for p in storage_dir.rglob("*") if p.is_file()])
    assert len(stored) == 1  # the uploaded archive only


async def test_state_is_recorded(world: World, db: AsyncSession) -> None:
    result = await run_import(world.editor, world.general, notion_export())
    row = await db.get(Import, uuid.UUID(result["id"]))

    assert row.state is ImportState.DONE
    assert row.archive_id is None


async def test_the_sweeper_requeues_stalled_runs_and_cancels_forgotten_analyses(
    world: World, db: AsyncSession
) -> None:
    forgotten = (await analyze(world.editor, world.general, notion_export())).json()["id"]
    stalled = (await analyze(world.editor, world.general, obsidian_vault())).json()["id"]
    assert (await world.editor.client.post(f"/imports/{stalled}/confirm")).status_code == 200
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.execute(update(Import).values(state_changed_at=datetime.now(UTC) - timedelta(days=8)))
    await db.commit()

    await tasks.sweep.func()

    rows = {row.id: row for row in await db.scalars(select(Import))}
    assert rows[uuid.UUID(forgotten)].state is ImportState.CANCELLED
    assert rows[uuid.UUID(forgotten)].archive_id is None
    assert rows[uuid.UUID(stalled)].state is ImportState.QUEUED
    names = (await db.scalars(text("SELECT task_name FROM procrastinate_jobs"))).all()
    assert sorted(names) == ["imports.run", "storage.purge"]


async def test_two_imports_take_the_tree_lock_before_writing(world: World, monkeypatch) -> None:
    ids = []
    for archive in (notion_export(), obsidian_vault()):
        import_id = (await analyze(world.editor, world.general, archive)).json()["id"]
        assert (await world.editor.client.post(f"/imports/{import_id}/confirm")).is_success
        ids.append(uuid.UUID(import_id))
    entered, release = asyncio.Event(), asyncio.Event()
    execute = service._execute

    async def hold_first(session, row, written):
        if row.id == ids[0]:
            entered.set()
            await release.wait()
        await execute(session, row, written)

    monkeypatch.setattr(service, "_execute", hold_first)
    first = asyncio.create_task(service.run_import(ids[0]))
    await asyncio.wait_for(entered.wait(), 5)
    second = asyncio.create_task(service.run_import(ids[1]))
    try:
        await wait_for_waiters(1)
    finally:
        release.set()
    assert await asyncio.gather(first, second) == [ImportState.DONE, ImportState.DONE]
