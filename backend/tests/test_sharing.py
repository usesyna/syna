"""Public links.

Acme is a company workspace: public links are off until an admin allows them.
Its General project has the default level 10; people read up to their
clearance: owner (everything), admin (20), editor (10), viewer (0). Secret is a
private project that only the owner and the admin reach.
"""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.config import get_settings
from syna.db import SessionLocal
from syna.pages import document, service
from syna.pages.models import Page
from syna.sharing import service as sharing
from syna.sharing.limits import public_limiter
from syna.sharing.models import PublicLink
from syna.sharing.router import RedactShareTokens

from .conftest import PASSWORD, Actor, Api, World
from .database_support import add_property, create_database, create_row, option_id
from .test_two_step import enrol


@pytest.fixture(autouse=True)
def _fresh_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    public_limiter.clear()
    yield
    public_limiter.clear()


# --- Helpers ----------------------------------------------------------------


async def allow(world: World, mode: str = "editors", **settings) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"public_links": mode, **settings}
    )
    assert response.status_code == 200, response.text


async def page(actor: Actor, project_id: str, title: str = "Handbook", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def upload(actor: Actor, project_id: str, level_rank: int = 0, name: str = "a.png") -> str:
    response = await actor.client.post(
        f"/projects/{project_id}/attachments",
        files={"file": (name, b"\x89PNG data", "image/png")},
        data={"level_rank": str(level_rank)},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def t(value: str, *marks: dict) -> dict:
    node = {"type": "text", "text": value}
    if marks:
        node["marks"] = list(marks)
    return node


def paragraph(*inline: dict) -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "paragraph", "content": list(inline)}],
    }


def callout(tone: str, *inline: dict, **extra: str) -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "callout", "attrs": {"tone": tone, **extra}, "content": list(inline)}],
    }


def image(url: str) -> dict:
    return {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": "image", "attrs": {"url": url, "caption": "A picture"}}],
    }


def attachment_url(attachment_id: str) -> str:
    return f"/api/v1/attachments/{attachment_id}/content"


def cite(item_id: str) -> dict:
    return {"type": document.MEMORY_CITATION, "attrs": {"itemId": item_id}}


def link_to(page_id: str) -> dict:
    return {"type": document.PAGE_MENTION, "attrs": {"pageId": page_id}}


def person(user: Actor) -> dict:
    return {"type": document.USER_MENTION, "attrs": {"userId": str(user.id)}}


async def store(page_id: str, *blocks: dict) -> None:
    """Store a document the way the realtime server does."""
    doc = document.load(None)
    document.replace_content(
        doc, {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}
    )
    plain, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await service.store_content(
            session,
            uuid.UUID(page_id),
            state=doc.get_update(),
            text=plain,
            snapshot=snapshot,
            editor_id=None,
        )
        await session.commit()


async def preview(actor: Actor, page_id: str, expect: int = 200, **body) -> dict:
    response = await actor.client.post(f"/pages/{page_id}/public-link/preview", json=body)
    assert response.status_code == expect, response.text
    return response.json()


def scope_of(shown: dict) -> dict:
    """What a confirmation sends back of the preview it confirms."""
    return {
        name: shown[name] for name in ("page_ids", "attachment_ids", "level_rank", "project_id")
    }


async def _current_scope(actor: Actor, page_id: str, include_subpages: bool) -> dict:
    """The scope of a fresh preview, when the actor may see one."""
    response = await actor.client.post(
        f"/pages/{page_id}/public-link/preview", json={"include_subpages": include_subpages}
    )
    return scope_of(response.json()) if response.status_code == 200 else {}


async def publish(actor: Actor, page_id: str, expect: int = 201, **body) -> dict:
    """Preview, then confirm that preview (unless the body says what it confirms)."""
    if "page_ids" not in body:
        body = {**await _current_scope(actor, page_id, body.get("include_subpages", False)), **body}
    response = await actor.client.post(
        f"/pages/{page_id}/public-link", json={"confirm": True, **body}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def state(actor: Actor, page_id: str) -> dict:
    response = await actor.client.get(f"/pages/{page_id}/public-link")
    assert response.status_code == 200, response.text
    return response.json()


async def change(actor: Actor, page_id: str, expect: int = 200, **body) -> dict:
    """Change a link; a confirmation again sends a fresh preview unless the body has one."""
    if (body.get("resume") or body.get("include_subpages")) and "page_ids" not in body:
        include = body.get("include_subpages")
        if include is None:
            current = await actor.client.get(f"/pages/{page_id}/public-link")
            include = bool((current.json().get("link") or {}).get("include_subpages"))
        body = {**await _current_scope(actor, page_id, include), **body}
    response = await actor.client.patch(f"/pages/{page_id}/public-link", json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def read(client: AsyncClient, token: str, path: str = "") -> Response:
    return await client.get(f"/public/shares/{token}{path}")


async def level(actor: Actor, page_id: str, rank: int) -> None:
    response = await actor.client.put(
        f"/pages/{page_id}/level", json={"level_rank": rank, "confirm_lowering": True}
    )
    assert response.status_code == 200, response.text


GONE = {
    "detail": "This link does not exist or is no longer available",
    "code": "public_link.not_found",
    "params": {},
}


async def assert_gone(client: AsyncClient, token: str, path: str = "") -> None:
    response = await read(client, token, path)
    assert (response.status_code, response.json()) == (404, GONE)


def placeholders(content: object) -> dict[str, int]:
    counts = {"citationPlaceholder": 0, "mentionPlaceholder": 0, "personPlaceholder": 0}
    pending = [content]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            if node.get("type") in counts:
                counts[node["type"]] += 1
            pending.append(node.get("content"))
    return counts


# --- Who may publish ----------------------------------------------------------


async def test_who_may_publish_follows_the_setting_the_role_and_the_clearance(
    world: World, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_page = await page(world.owner, world.general, level_rank=10)
    high = await page(world.owner, world.general, "Board", level_rank=20)

    # Off by default in a company workspace, for everyone.
    for actor in (world.owner, world.admin, world.editor):
        refused = await preview(actor, open_page["id"], expect=403)
        assert refused["code"] == "public_link.disabled"
        assert (await publish(actor, open_page["id"], expect=403))["code"] == "public_link.disabled"

    await allow(world, "admins")
    refused = await publish(world.editor, open_page["id"], expect=403)
    assert (refused["code"], refused["params"]) == ("permission.role_required", {"role": "admin"})
    await publish(world.admin, open_page["id"])
    # The admin's clearance covers the page; the editor cannot even open the higher one.
    assert (
        await world.editor.client.post(f"/pages/{high['id']}/public-link/preview", json={})
    ).status_code == 404

    await allow(world, "editors")
    other = await page(world.owner, world.general, "Other", level_rank=0)
    refused = await publish(world.viewer, other["id"], expect=403)
    assert (refused["code"], refused["params"]) == ("permission.role_required", {"role": "editor"})
    await publish(world.editor, other["id"])
    assert (await publish(world.editor, other["id"], expect=409))["code"] == "public_link.exists"

    # Widening the audience needs a browser session, never a token.
    token_client, _ = await api.token(world.owner)
    third = await page(world.owner, world.general, "Third", level_rank=0)
    response = await token_client.post(f"/pages/{third['id']}/public-link", json={"confirm": True})
    assert (response.status_code, response.json()["code"]) == (403, "auth.session_required")

    # The operator can forbid public links on the whole instance.
    token = (await state(world.editor, other["id"]))["link"]["token"]
    assert (await read(api.client(), token)).status_code == 200
    monkeypatch.setattr(get_settings(), "public_links_enabled", False)
    refused = await publish(world.owner, third["id"], expect=403)
    assert refused["code"] == "public_link.disabled_on_instance"
    await assert_gone(api.client(), token)
    assert (await state(world.editor, other["id"]))["link"]["status"] == "unavailable"


async def test_personal_workspaces_allow_public_links_by_default(api: Api, world: World) -> None:
    workspaces = (await world.editor.client.get("/workspaces")).json()
    personal = next(w for w in workspaces if w["kind"] == "personal")
    settings = await world.editor.client.get(f"/workspaces/{personal['id']}/settings")
    assert settings.json()["public_links"] == "editors"
    project = await api.default_project(world.editor, personal["id"])
    mine = await page(world.editor, project["id"], "Recipes")
    created = await publish(world.editor, mine["id"])
    assert (await read(api.client(), created["link"]["token"])).json()["title"] == "Recipes"


async def test_a_public_page_carries_the_look_of_the_instance_and_nothing_else_of_it(
    api: Api, world: World
) -> None:
    workspaces = (await world.editor.client.get("/workspaces")).json()
    personal = next(w for w in workspaces if w["kind"] == "personal")
    project = await api.default_project(world.editor, personal["id"])
    created = await publish(world.editor, (await page(world.editor, project["id"], "Look"))["id"])
    token = created["link"]["token"]
    anonymous = api.client()
    assert (await read(anonymous, token)).json()["appearance"] == {
        "palette": "pine",
        "font_pair": "syna",
    }

    changed = await world.owner.client.patch(
        "/instance/settings", json={"palette": "plum", "font_pair": "editorial"}
    )
    assert changed.status_code == 200
    body = (await read(anonymous, token)).json()
    assert body["appearance"] == {"palette": "plum", "font_pair": "editorial"}
    assert (await read(anonymous, token, f"/pages/{body['id']}")).json()["appearance"] == {
        "palette": "plum",
        "font_pair": "editorial",
    }


async def test_creating_needs_the_confirmation_of_the_preview(world: World) -> None:
    await allow(world)
    target = await page(world.editor, world.general, level_rank=0)
    shown = await preview(world.editor, target["id"])
    refused = await world.editor.client.post(
        f"/pages/{target['id']}/public-link", json=scope_of(shown)
    )
    assert (refused.status_code, refused.json()["code"]) == (
        409,
        "public_link.confirmation_required",
    )
    assert (await state(world.editor, target["id"]))["link"] is None
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    assert (await publish(world.editor, target["id"], expect=422, expires_at=past))["code"] == (
        "public_link.expiry_in_past"
    )


# --- What is public -------------------------------------------------------------


async def test_the_preview_says_exactly_what_the_public_reads(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    root = await page(owner, world.general, "Handbook", level_rank=10)
    child = await page(owner, world.general, "Onboarding", parent_id=root["id"], level_rank=10)
    grandchild = await page(owner, world.general, "Laptops", parent_id=child["id"], level_rank=10)
    above = await page(owner, world.general, "Salaries", parent_id=root["id"], level_rank=20)
    under_above = await page(owner, world.general, "Bands", parent_id=above["id"], level_rank=20)
    trashed = await page(owner, world.general, "Old", parent_id=root["id"], level_rank=10)
    await owner.client.delete(f"/pages/{trashed['id']}")
    outside = await page(owner, world.general, "Elsewhere", level_rank=10)
    item = (
        await owner.client.post(
            "/memory/items",
            json={"project_id": world.general, "title": "Note", "body": "x", "level_rank": 0},
        )
    ).json()
    shown = await upload(owner, world.general, 10)
    too_high = await upload(owner, world.general, 20)
    other_project = await upload(owner, world.secret, 0)
    thrown = await upload(owner, world.general, 0)
    assert (await owner.client.delete(f"/attachments/{thrown}")).status_code == 204
    unreferenced = await upload(owner, world.general, 0)

    await store(
        root["id"],
        paragraph(
            t("Ask Editor first "), person(world.editor), person(world.viewer), cite(item["id"])
        ),
        paragraph(link_to(child["id"]), link_to(above["id"]), link_to(outside["id"])),
        image(attachment_url(shown)),
        image(attachment_url(too_high)),
    )
    await store(
        child["id"],
        paragraph(cite(item["id"]), link_to(root["id"])),
        image(attachment_url(other_project)),
    )
    await store(grandchild["id"], image(attachment_url(thrown)), image(attachment_url(shown)))
    await store(above["id"], image(attachment_url(unreferenced)), paragraph(cite(item["id"])))

    expected = await preview(world.editor, root["id"], include_subpages=True)
    assert expected == {
        "title": "Handbook",
        "project_id": world.general,
        "level_rank": 10,
        "include_subpages": True,
        "subpages": 2,
        "attachments": 1,
        "citations": 0,
        # The page above the link and the one outside it.
        "page_mentions": 0,
        # The viewer's name is not written in the page; the editor's is.
        "people": 1,
        "living_blocks": 0,
        "embedded_whiteboards": 0,
        "embedded_databases": 0,
        "databases": 0,
        "workspace_name_shown": False,
        "page_ids": [root["id"], child["id"], grandchild["id"]],
        "attachment_ids": [shown],
        # Only for a page that already has a link.
        "new_subpages": None,
        "new_attachments": None,
    }
    without = await preview(world.editor, root["id"])
    assert (without["subpages"], without["citations"], without["page_mentions"]) == (0, 0, 0)

    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]
    served = (await read(anonymous, token)).json()
    assert [(p["title"], p["parent_id"]) for p in served["pages"]] == [
        ("Handbook", None),
        ("Onboarding", root["id"]),
        ("Laptops", child["id"]),
    ]
    counts = placeholders(served["content"])
    attachments = set()
    for shared in served["pages"][1:]:
        response = await read(anonymous, token, f"/pages/{shared['id']}")
        assert response.status_code == 200
        for name, count in placeholders(response.json()["content"]).items():
            counts[name] += count
    assert counts == {
        "citationPlaceholder": expected["citations"],
        "mentionPlaceholder": expected["page_mentions"],
        "personPlaceholder": expected["people"],
    }
    for attachment in (shown, too_high, other_project, thrown, unreferenced, str(uuid.uuid4())):
        response = await read(anonymous, token, f"/attachments/{attachment}")
        if response.status_code == 200:
            attachments.add(attachment)
            assert response.content == b"\x89PNG data"
        else:
            assert (response.status_code, response.json()) == (404, GONE)
    assert attachments == {shown}
    assert len(attachments) == expected["attachments"]
    # Pages that are not part of the link are not reachable through it.
    for hidden in (above, under_above, trashed, outside):
        await assert_gone(anonymous, token, f"/pages/{hidden['id']}")


async def test_a_living_block_is_never_public(world: World, anonymous: AsyncClient) -> None:
    """Derived from memory the page's signed-in readers open: never for anonymous readers."""
    await allow(world)
    root = await page(world.owner, world.general, "Status", level_rank=10)
    other = await page(world.owner, world.general, "Roadmap", level_rank=10)
    item = (
        await world.owner.client.post(
            "/memory/items",
            json={"project_id": world.general, "title": "Note", "body": "x", "level_rank": 0},
        )
    ).json()
    living = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "livingBlock",
                "attrs": {
                    "ruleId": str(uuid.uuid4()),
                    "updatedAt": "2026-11-17T10:00:00+00:00",
                    "sources": json.dumps([item["id"]]),
                    "status": "ready",
                    "contentHash": "abc",
                },
            },
            {
                "type": "blockGroup",
                "content": [
                    paragraph(t("Derived statement "), cite(item["id"]), link_to(other["id"])),
                    paragraph(t("Another derived statement"), person(world.editor)),
                ],
            },
        ],
    }
    await store(root["id"], paragraph(t("Written by hand")), living)

    shown = await preview(world.editor, root["id"])
    assert shown["living_blocks"] == 1
    assert (shown["citations"], shown["page_mentions"], shown["people"]) == (0, 0, 0)
    token = (await publish(world.editor, root["id"]))["link"]["token"]
    served = await read(anonymous, token)
    assert served.status_code == 200, served.text
    body = json.dumps(served.json()["content"])
    assert "Written by hand" in body
    for hidden in ("livingBlock", "Derived statement", "Another derived", item["id"], other["id"]):
        assert hidden not in body
    assert placeholders(served.json()["content"]) == {
        "citationPlaceholder": 0,
        "mentionPlaceholder": 0,
        "personPlaceholder": 0,
    }


async def test_every_inline_shape_is_made_safe(world: World, anonymous: AsyncClient) -> None:
    await allow(world, public_links_show_workspace=True)
    root = await page(world.owner, world.general, "Handbook", level_rank=10)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=10)
    hidden = await page(world.owner, world.general, "Secret plans", level_rank=10)
    item_id = str(uuid.uuid4())
    thread_id = str(uuid.uuid4())
    shown = await upload(world.owner, world.general, 0)
    hidden_file = await upload(world.owner, world.general, 20)
    await store(
        root["id"],
        paragraph(
            t("Hello Editor, "),
            t("bold", {"type": "bold"}),
            t(
                " anchored",
                {"type": "commentAnchor", "attrs": {"threadId": thread_id}},
                {"type": "italic"},
            ),
            t(" overlap", {"type": "commentAnchor--x1", "attrs": {"threadId": thread_id}}),
            cite(item_id),
            link_to(child["id"]),
            link_to(hidden["id"]),
            person(world.editor),
            person(world.admin),
        ),
        image(attachment_url(shown)),
        image(f"https://syna.example.com{attachment_url(hidden_file)}"),
        image("https://example.com/cat.png"),
    )
    token = (await publish(world.owner, root["id"], include_subpages=True))["link"]["token"]
    served = (await read(anonymous, token)).json()

    assert served["workspace_name"] == "Acme"
    blocks = served["content"]["content"][0]["content"]
    assert blocks[0]["content"][0]["content"] == [
        {"type": "text", "text": "Hello Editor, "},
        {"type": "text", "text": "bold", "marks": [{"type": "bold"}]},
        {"type": "text", "text": " anchored", "marks": [{"type": "italic"}]},
        {"type": "text", "text": " overlap"},
        {"type": "pageMention", "attrs": {"pageId": child["id"]}},
        {"type": "text", "text": "Editor"},
        {"type": "personPlaceholder"},
    ]
    assert [block["content"][0]["attrs"]["url"] for block in blocks[1:]] == [
        f"/api/v1/public/shares/{token}/attachments/{shown}",
        "",
        "https://example.com/cat.png",
    ]
    dumped = json.dumps(served)
    for secret in (
        item_id,
        thread_id,
        hidden["id"],
        hidden_file,
        "Admin",
        "Secret plans",
        world.acme,
    ):
        assert secret not in dumped
    assert "commentAnchor" not in dumped


async def test_public_content_keeps_only_known_shapes_and_safe_addresses(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Handbook", level_rank=10)
    shown = await upload(world.owner, world.general, 0)

    def link(href: str, **extra: str) -> dict:
        return {"type": "link", "attrs": {"href": href, **extra}}

    unsafe = [
        "javascript:alert(1)",
        " JaVaScRiPt:alert(1)",
        "java\tscript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "vbscript:msgbox(1)",
        "//evil.example.com/x",
        "/api/v1/auth/me",
        "https:/no-host",
    ]
    await store(
        root["id"],
        paragraph(
            t("safe", link("https://example.com/a", target="_blank", onclick="steal()")),
            t(" mail", link("mailto:team@example.com")),
            *(t(f" bad{i}", link(href)) for i, href in enumerate(unsafe)),
            t(" colored", {"type": "textColor", "attrs": {"stringValue": "red"}}),
            t(" odd", {"type": "blink"}, {"type": "italic"}),
            {"type": "script", "content": [t("alert(1)")]},
        ),
        image("HTTPS://example.com/a.png"),
        image(attachment_url(shown)),
        *(image(href) for href in unsafe),
        {
            "type": "blockContainer",
            "attrs": {"id": str(uuid.uuid4())},
            "content": [{"type": "iframe", "attrs": {"src": "https://evil.example.com"}}],
        },
    )
    token = (await publish(world.owner, root["id"]))["link"]["token"]
    served = (await read(anonymous, token)).json()
    blocks = served["content"]["content"][0]["content"]

    assert blocks[0]["content"][0]["content"] == [
        t("safe", link("https://example.com/a")),
        t(" mail", link("mailto:team@example.com")),
        *(t(f" bad{i}") for i in range(len(unsafe))),
        t(" colored", {"type": "textColor", "attrs": {"stringValue": "red"}}),
        t(" odd", {"type": "italic"}),
    ]
    assert [block["content"][0]["attrs"]["url"] for block in blocks[1 : 3 + len(unsafe)]] == [
        "HTTPS://example.com/a.png",
        f"/api/v1/public/shares/{token}/attachments/{shown}",
        *([""] * len(unsafe)),
    ]
    # A block of a type the editor does not know keeps its container, nothing else.
    assert blocks[-1] == {"type": "blockContainer", "attrs": {"id": blocks[-1]["attrs"]["id"]}}
    dumped = json.dumps(served).lower()
    for gone in ("javascript", "vbscript", "data:", "evil", 'script"', "onclick", "_blank"):
        assert gone not in dumped, gone


# --- Safety rails ---------------------------------------------------------------


async def test_the_public_page_carries_the_width_of_the_page(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=0)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    assert (await read(anonymous, token)).json()["full_width"] is True
    await world.editor.client.patch(f"/pages/{root['id']}", json={"full_width": False})
    assert (await read(anonymous, token)).json()["full_width"] is False
    assert (await read(anonymous, token, f"/pages/{child['id']}")).json()["full_width"] is True
    changed = await world.owner.client.patch(
        f"/workspaces/{world.acme}", json={"page_display": {"full_width": False}}
    )
    assert changed.status_code == 200, changed.text
    assert (await read(anonymous, token, f"/pages/{child['id']}")).json()["full_width"] is False
    changed = await world.owner.client.patch(
        f"/projects/{world.general}", json={"page_display": {"full_width": True}}
    )
    assert changed.status_code == 200, changed.text
    assert (await read(anonymous, token)).json()["full_width"] is False
    assert (await read(anonymous, token, f"/pages/{child['id']}")).json()["full_width"] is True
    await world.editor.client.patch(f"/pages/{root['id']}", json={"full_width": None})
    assert (await read(anonymous, token)).json()["full_width"] is True
    assert (await state(world.editor, root["id"]))["published"] is True


async def test_the_public_page_carries_whether_it_lists_its_sub_pages(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=0)
    await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    served = (await read(anonymous, token)).json()
    assert (served["show_subpages"], [p["title"] for p in served["pages"]]) == (
        True,
        ["Root", "Child"],
    )
    changed = await world.owner.client.patch(
        f"/projects/{world.general}", json={"page_display": {"show_subpages": False}}
    )
    assert changed.status_code == 200, changed.text
    assert (await read(anonymous, token)).json()["show_subpages"] is False
    await world.editor.client.patch(f"/pages/{root['id']}", json={"show_subpages": True})
    assert (await read(anonymous, token)).json()["show_subpages"] is True
    await world.editor.client.patch(f"/pages/{root['id']}", json={"show_subpages": None})
    assert (await read(anonymous, token)).json()["show_subpages"] is False
    # Hiding the backlinks of the page tells nothing to the link: it never lists them.
    await world.editor.client.patch(f"/pages/{root['id']}", json={"show_backlinks": False})
    assert "show_backlinks" not in (await read(anonymous, token)).json()


async def test_sub_pages_follow_the_level_of_the_shared_page_at_view_time(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    root = await page(owner, world.general, "Root", level_rank=0)
    low = await page(owner, world.general, "Low", parent_id=root["id"], level_rank=0)
    mid = await page(owner, world.general, "Mid", parent_id=root["id"], level_rank=10)
    extra = await page(owner, world.general, "Extra", parent_id=root["id"], level_rank=0)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    def titles(response: Response) -> list[str]:
        return [p["title"] for p in response.json()["pages"]]

    assert titles(await read(anonymous, token)) == ["Root", "Low", "Extra"]
    # A sub-page raised above the shared page leaves the link at once...
    await level(owner, low["id"], 10)
    assert titles(await read(anonymous, token)) == ["Root", "Extra"]
    await assert_gone(anonymous, token, f"/pages/{low['id']}")
    # ...and lowering it again does not publish it again.
    await level(owner, low["id"], 0)
    assert titles(await read(anonymous, token)) == ["Root", "Extra"]
    # Nor does restoring a trashed sub-page.
    await owner.client.delete(f"/pages/{extra['id']}")
    await owner.client.post(f"/pages/{extra['id']}/restore")
    assert titles(await read(anonymous, token)) == ["Root"]
    assert (await state(world.editor, mid["id"]))["published"] is False

    # Resuming is a new confirmation of what is public now.
    resumed = await preview(world.editor, root["id"], include_subpages=True, resume=True)
    assert resumed["subpages"] == 2
    assert (await change(world.editor, root["id"], 409, resume=True))["code"] == (
        "public_link.confirmation_required"
    )
    await change(world.editor, root["id"], resume=True, confirm=True)
    assert titles(await read(anonymous, token)) == ["Root", "Low", "Extra"]
    assert (await state(world.viewer, low["id"]))["published_via_page_id"] == root["id"]


async def test_the_list_of_child_pages_is_an_empty_block_and_names_only_served_pages(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    root = await page(owner, world.general, "Root", level_rank=0)
    await page(owner, world.general, "Open sub-page", parent_id=root["id"], level_rank=0)
    await page(owner, world.general, "Internal sub-page", parent_id=root["id"], level_rank=10)
    block = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [{"type": document.CHILD_PAGES_BLOCK}],
    }
    await store(root["id"], block)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    served = (await read(anonymous, token)).json()
    # The block carries nothing of any page: the reader draws it from the pages of the link.
    assert served["content"]["content"][0]["content"] == [block]
    assert [p["title"] for p in served["pages"]] == ["Root", "Open sub-page"]
    assert "Internal" not in json.dumps(served["content"])


async def test_an_embed_and_a_link_card_without_every_attribute_are_public(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=0)
    url = "https://example.org/talk"
    await store(
        root["id"],
        *(
            {"type": "blockContainer", "content": [{"type": kind, "attrs": {"url": url}}]}
            for kind in ("embed", "bookmark")
        ),
    )
    token = (await publish(world.owner, root["id"]))["link"]["token"]
    served = await read(anonymous, token)
    assert served.status_code == 200, served.text
    blocks = served.json()["content"]["content"][0]["content"]
    assert [block["content"][0] for block in blocks] == [
        {"type": "embed", "attrs": {"url": url}},
        {"type": "bookmark", "attrs": {"url": url}},
    ]


async def test_a_callout_is_public_with_its_text_and_its_tone_only(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=0)

    await store(
        root["id"],
        callout(
            "warning",
            t("Mind the "),
            t("gap", {"type": "bold"}),
            onclick="steal()",
            url="https://evil.example.com",
            backgroundColor="red",
        ),
        callout("decision", t("Shipped"), icon="idea", color="blue"),
        callout("sparkle", t("Unknown tone"), icon="sparkle", color="pink"),
    )
    token = (await publish(world.owner, root["id"]))["link"]["token"]
    served = (await read(anonymous, token)).json()

    blocks = served["content"]["content"][0]["content"]
    shown = [block["content"][0] for block in blocks]
    assert [(node["type"], node["attrs"]) for node in shown] == [
        ("callout", {"tone": "warning"}),
        ("callout", {"tone": "decision", "icon": "idea", "color": "blue"}),
        ("callout", {"tone": "note"}),
    ]
    assert shown[0]["content"] == [t("Mind the "), t("gap", {"type": "bold"})]
    assert shown[1]["content"] == [t("Shipped")]
    dumped = json.dumps(served).lower()
    for gone in ("onclick", "evil", "backgroundcolor", "sparkle"):
        assert gone not in dumped, gone


async def test_pages_and_files_added_after_publishing_wait_for_a_new_confirmation(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    root = await page(owner, world.general, "Root", level_rank=0)
    child = await page(owner, world.general, "Child", parent_id=root["id"], level_rank=0)
    shown = await upload(owner, world.general, 0, "shown.png")
    await store(root["id"], paragraph(t("Version one")), image(attachment_url(shown)))
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]

    def titles(response: Response) -> list[str]:
        return [p["title"] for p in response.json()["pages"]]

    def urls(response: Response) -> list[str]:
        blocks = response.json()["content"]["content"][0]["content"]
        return [
            b["content"][0]["attrs"]["url"] for b in blocks if b["content"][0]["type"] == "image"
        ]

    # A page created under the shared page, one moved there and a file pasted later.
    created = await page(owner, world.general, "Created later", parent_id=root["id"], level_rank=0)
    elsewhere = await page(owner, world.general, "Moved later", level_rank=0)
    moved = await owner.client.post(
        f"/pages/{elsewhere['id']}/move", json={"parent_id": child["id"]}
    )
    assert moved.status_code == 200, moved.text
    pasted = await upload(owner, world.general, 0, "pasted.png")
    await store(
        root["id"],
        paragraph(t("Version two")),
        image(attachment_url(shown)),
        image(attachment_url(pasted)),
    )

    served = await read(anonymous, token)
    assert titles(served) == ["Root", "Child"]
    # Edits of a confirmed page stay live; the new file is an empty address, like any file
    # the link does not serve.
    assert "Version two" in json.dumps(served.json()["content"])
    assert urls(served) == [f"/api/v1/public/shares/{token}/attachments/{shown}", ""]
    await assert_gone(anonymous, token, f"/pages/{created['id']}")
    await assert_gone(anonymous, token, f"/pages/{elsewhere['id']}")
    await assert_gone(anonymous, token, f"/attachments/{pasted}")
    assert (await state(world.viewer, created["id"]))["published"] is False

    # Who manages the link sees what is waiting; readers of the page do not.
    link = (await state(world.editor, root["id"]))["link"]
    assert (link["pending_subpages"], link["pending_attachments"]) == (2, 1)
    link = (await state(world.viewer, root["id"]))["link"]
    assert (link["pending_subpages"], link["pending_attachments"]) == (None, None)
    shown_preview = await preview(world.editor, root["id"], include_subpages=True)
    assert (shown_preview["new_subpages"], shown_preview["new_attachments"]) == (2, 1)
    assert set(shown_preview["page_ids"]) == {
        root["id"],
        child["id"],
        created["id"],
        elsewhere["id"],
    }
    assert set(shown_preview["attachment_ids"]) == {shown, pasted}

    # Confirming publishes exactly the pages and files of the preview it echoes.
    assert (await change(world.editor, root["id"], 409, resume=True))["code"] == (
        "public_link.confirmation_required"
    )
    # A page added after the preview: the preview is stale, the fresh one comes back.
    after = await page(
        owner, world.general, "After the preview", parent_id=root["id"], level_rank=0
    )
    stale = await change(
        world.editor, root["id"], 409, resume=True, confirm=True, **scope_of(shown_preview)
    )
    assert stale["code"] == "public_link.preview_stale"
    fresh = stale["params"]["preview"]
    assert set(fresh["page_ids"]) == {*shown_preview["page_ids"], after["id"]}
    await change(world.editor, root["id"], resume=True, confirm=True, **scope_of(fresh))
    served = await read(anonymous, token)
    assert titles(served) == ["Root", "Child", "Moved later", "Created later", "After the preview"]
    assert urls(served)[1] == f"/api/v1/public/shares/{token}/attachments/{pasted}"
    assert (await read(anonymous, token, f"/attachments/{pasted}")).status_code == 200
    link = (await state(world.editor, root["id"]))["link"]
    assert (link["pending_subpages"], link["pending_attachments"]) == (0, 0)


async def test_a_confirmation_publishes_only_the_preview_it_sends_back(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=10)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=10)
    url = f"/pages/{root['id']}/public-link"
    shown = await preview(world.admin, root["id"], include_subpages=True)

    async def refused(body: dict, expect: tuple[int, str], method: str = "post") -> dict:
        response = await getattr(world.admin.client, method)(url, json=body)
        assert (response.status_code, response.json()["code"]) == expect, response.text
        return response.json()

    # Either list, the level or the project left out: nothing is defaulted.
    confirm = {"confirm": True, "include_subpages": True, **scope_of(shown)}
    for missing in ("page_ids", "attachment_ids", "level_rank", "project_id"):
        body = {name: value for name, value in confirm.items() if name != missing}
        await refused(body, (422, "public_link.scope_required"))

    # The level rises between the preview and the confirmation.
    solo = await page(world.owner, world.general, "Solo", level_rank=10)
    solo_preview = await preview(world.admin, solo["id"])
    await level(world.owner, solo["id"], 20)
    response = await world.admin.client.post(
        f"/pages/{solo['id']}/public-link", json={"confirm": True, **scope_of(solo_preview)}
    )
    assert (response.status_code, response.json()["code"]) == (409, "public_link.preview_stale")
    assert response.json()["params"]["preview"]["level_rank"] == 20
    assert (await state(world.admin, solo["id"]))["link"] is None
    # A sub-page is added in between.
    added = await page(world.owner, world.general, "Added", parent_id=root["id"], level_rank=10)
    stale = await refused(confirm, (409, "public_link.preview_stale"))
    assert added["id"] in stale["params"]["preview"]["page_ids"]
    # A narrower list is not the preview either.
    narrower = {**confirm, "page_ids": [root["id"], child["id"]]}
    await refused(narrower, (409, "public_link.preview_stale"))
    token = (
        await publish(
            world.admin, root["id"], include_subpages=True, **scope_of(stale["params"]["preview"])
        )
    )["link"]["token"]
    assert (await read(anonymous, token)).status_code == 200

    # Resuming, and taking the link over, are bound to their preview the same way.
    await level(world.owner, root["id"], 20)
    await level(world.owner, root["id"], 10)
    shown = await preview(world.editor, root["id"], include_subpages=True)
    await page(world.owner, world.general, "Later", parent_id=root["id"], level_rank=10)
    resume = {"resume": True, "confirm": True}
    await refused(resume, (422, "public_link.scope_required"), "patch")
    for actor in (world.admin, world.editor):
        response = await actor.client.patch(url, json={**resume, **scope_of(shown)})
        assert (response.status_code, response.json()["code"]) == (409, "public_link.preview_stale")
    await assert_gone(anonymous, token)
    taken = await change(world.editor, root["id"], resume=True, confirm=True)
    assert taken["link"]["confirmed_by"]["id"] == str(world.editor.id)
    assert (await read(anonymous, token)).status_code == 200


def page_titles(response: Response) -> list[str]:
    return [p["title"] for p in response.json()["pages"]]


def file_urls(response: Response) -> list[str]:
    blocks = response.json()["content"]["content"][0]["content"]
    return [b["content"][0]["attrs"]["url"] for b in blocks if b["content"][0]["type"] == "image"]


async def move(actor: Actor, page_id: str, **body) -> None:
    response = await actor.client.post(f"/pages/{page_id}/move", json=body)
    assert response.status_code == 200, response.text


async def test_confirmed_pages_that_leave_the_link_need_a_new_confirmation(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=10)
    children = {
        name: await page(world.owner, world.general, name, parent_id=root["id"], level_rank=10)
        for name in ("Moved", "Raised", "Trashed")
    }
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]
    assert page_titles(await read(anonymous, token)) == ["Root", "Moved", "Raised", "Trashed"]

    # Out of the shared subtree within the project, edited privately, then back.
    await move(world.owner, children["Moved"]["id"], parent_id=None)
    await store(children["Moved"]["id"], paragraph(t("Private draft")))
    await move(world.owner, children["Moved"]["id"], parent_id=root["id"])
    # Above the shared page, then down again.
    await level(world.owner, children["Raised"]["id"], 20)
    await level(world.owner, children["Raised"]["id"], 10)
    # Trashed, then restored.
    assert (
        await world.owner.client.delete(f"/pages/{children['Trashed']['id']}")
    ).status_code == 204
    restored = await world.owner.client.post(f"/pages/{children['Trashed']['id']}/restore")
    assert restored.status_code == 200, restored.text

    assert page_titles(await read(anonymous, token)) == ["Root"]
    for child in children.values():
        await assert_gone(anonymous, token, f"/pages/{child['id']}")
    link = (await state(world.editor, root["id"]))["link"]
    assert (link["status"], link["pending_subpages"]) == ("active", 3)

    # Confirmed again; then the shared page goes below its sub-pages and back up.
    await change(world.editor, root["id"], resume=True, confirm=True)
    assert len(page_titles(await read(anonymous, token))) == 4
    await level(world.owner, root["id"], 0)
    await level(world.owner, root["id"], 10)
    assert page_titles(await read(anonymous, token)) == ["Root"]


async def test_confirmed_files_that_leave_the_link_need_a_new_confirmation(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=10)
    uploaded = await world.owner.client.post(
        f"/projects/{world.general}/files",
        files=[("files", ("notes.png", b"\x89PNG notes", "image/png"))],
        data={"level_rank": "10"},
    )
    assert uploaded.status_code == 201, uploaded.text
    [memory_file] = uploaded.json()
    item_id, raised = memory_file["item"]["id"], memory_file["attachment_id"]
    kept = await upload(world.owner, world.general, 10, "kept.png")
    removed = await upload(world.owner, world.general, 10, "removed.png")
    files = (raised, kept, removed)
    await store(root["id"], *(image(attachment_url(file)) for file in files))
    token = (await publish(world.editor, root["id"]))["link"]["token"]
    for file in files:
        assert (await read(anonymous, token, f"/attachments/{file}")).status_code == 200

    # The file of a memory item raised above the link, then lowered again.
    item_level = f"/memory/items/{item_id}/level"
    up = await world.owner.client.put(item_level, json={"level_rank": 20})
    assert up.status_code == 200, up.text
    down = await world.owner.client.put(item_level, json={"level_rank": 10, "lowering": True})
    assert down.status_code == 200, down.text
    # A file taken out of the page, then put back.
    await store(root["id"], image(attachment_url(raised)), image(attachment_url(kept)))
    await store(root["id"], *(image(attachment_url(file)) for file in files))

    assert (await read(anonymous, token, f"/attachments/{kept}")).status_code == 200
    await assert_gone(anonymous, token, f"/attachments/{raised}")
    await assert_gone(anonymous, token, f"/attachments/{removed}")
    assert file_urls(await read(anonymous, token)) == [
        "",
        f"/api/v1/public/shares/{token}/attachments/{kept}",
        "",
    ]
    assert (await state(world.editor, root["id"]))["link"]["pending_attachments"] == 2


async def test_a_confirmed_sub_page_moved_to_another_project_and_back_stays_private(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=10)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=10)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]
    assert page_titles(await read(anonymous, token)) == ["Root", "Child"]

    # Into the private project: fewer readers, nothing to confirm.
    await move(world.owner, child["id"], project_id=world.secret, parent_id=None)
    await store(child["id"], paragraph(t("Private draft")))
    # Back under the shared page: a widening move, confirmed, and still not public.
    back = {"project_id": world.general, "parent_id": root["id"]}
    refused = await world.owner.client.post(f"/pages/{child['id']}/move", json=back)
    assert refused.json()["code"] == "page.widening_confirmation_required"
    await move(world.owner, child["id"], **back, confirm_widening=True)
    assert page_titles(await read(anonymous, token)) == ["Root"]
    await assert_gone(anonymous, token, f"/pages/{child['id']}")
    assert (await state(world.editor, root["id"]))["link"]["pending_subpages"] == 1


async def test_a_view_withdraws_what_it_finds_no_longer_qualifying(
    db: AsyncSession, world: World, anonymous: AsyncClient
) -> None:
    """The safety net for a change that reached no event."""
    await allow(world)
    root = await page(world.owner, world.general, "Root", level_rank=10)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=10)
    token = (await publish(world.editor, root["id"], include_subpages=True))["link"]["token"]
    child_id = uuid.UUID(child["id"])

    await db.execute(update(Page).where(Page.id == child_id).values(parent_id=None))
    await db.commit()
    assert page_titles(await read(anonymous, token)) == ["Root"]
    await db.execute(
        update(Page).where(Page.id == child_id).values(parent_id=uuid.UUID(root["id"]))
    )
    await db.commit()
    assert page_titles(await read(anonymous, token)) == ["Root"]
    assert (await state(world.editor, root["id"]))["link"]["pending_subpages"] == 1


@pytest.mark.parametrize("how", ["raise", "trash", "move", "setting"])
async def test_changes_to_the_page_stop_the_link_at_once_and_undoing_them_does_not_republish(
    world: World, anonymous: AsyncClient, how: str
) -> None:
    await allow(world)
    target = await page(world.owner, world.general, level_rank=10)
    token = (await publish(world.editor, target["id"]))["link"]["token"]
    assert (await read(anonymous, token)).status_code == 200

    if how == "raise":
        await level(world.owner, target["id"], 20)
        await assert_gone(anonymous, token)
        await level(world.owner, target["id"], 10)
    elif how == "trash":
        await world.owner.client.delete(f"/pages/{target['id']}")
        await assert_gone(anonymous, token)
        await world.owner.client.post(f"/pages/{target['id']}/restore")
    elif how == "move":
        moved = await world.owner.client.post(
            f"/pages/{target['id']}/move", json={"project_id": world.secret, "parent_id": None}
        )
        assert moved.status_code == 200
        await assert_gone(anonymous, token)
        back = await world.owner.client.post(
            f"/pages/{target['id']}/move",
            json={"project_id": world.general, "parent_id": None, "confirm_widening": True},
        )
        assert back.status_code == 200, back.text
    else:
        await allow(world, "off")
        await assert_gone(anonymous, token)
        await allow(world, "editors")

    await assert_gone(anonymous, token)
    current = await state(world.editor, target["id"])
    reason = {
        "raise": "level_raised",
        "trash": "trashed",
        "move": "moved",
        "setting": "setting_off",
    }
    assert (current["link"]["status"], current["link"]["suspended_reason"]) == (
        "suspended",
        reason[how],
    )
    assert current["published"] is False
    await change(world.editor, target["id"], resume=True, confirm=True)
    assert (await read(anonymous, token)).status_code == 200


async def test_a_link_stops_when_who_confirmed_it_can_no_longer_publish(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    target = await page(world.owner, world.general, level_rank=0)
    token = (await publish(world.editor, target["id"]))["link"]["token"]
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert demoted.status_code == 200, demoted.text
    await assert_gone(anonymous, token)
    link = (await state(world.owner, target["id"]))["link"]
    assert (link["status"], link["suspended_reason"]) == ("suspended", "cannot_publish")


async def test_a_link_stops_while_its_confirmer_misses_the_required_second_step(
    world: World, anonymous: AsyncClient
) -> None:
    await enrol(world.owner)
    await enrol(world.editor)
    await allow(world, require_two_step=True)
    target = await page(world.owner, world.general, level_rank=0)
    token = (await publish(world.editor, target["id"]))["link"]["token"]
    assert (await read(anonymous, token)).status_code == 200

    # The instance admin turns the editor's two-step verification off: the
    # workspace no longer lets them in, so their link stops too.
    reset = await world.owner.client.post(
        f"/instance/users/{world.editor.id}/two-step/reset", json={"password": PASSWORD}
    )
    assert reset.status_code == 204, reset.text
    await assert_gone(anonymous, token)
    link = (await state(world.owner, target["id"]))["link"]
    assert (link["status"], link["suspended_reason"]) == ("suspended", "cannot_publish")

    # Once they could publish again, the link serves what was confirmed.
    signed_in = await world.editor.client.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert signed_in.status_code == 200, signed_in.text
    await enrol(world.editor)
    assert (await read(anonymous, token)).status_code == 200
    assert (await state(world.owner, target["id"]))["link"]["status"] == "active"


async def test_links_follow_the_current_publishing_rule_and_can_be_taken_over(
    world: World, anonymous: AsyncClient
) -> None:
    async def member(actor: Actor, **fields) -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{actor.id}", json=fields
        )
        assert response.status_code == 200, response.text

    async def suspended(page_id: str, token: str, reason: str = "cannot_publish") -> None:
        await assert_gone(anonymous, token)
        link = (await state(world.owner, page_id))["link"]
        assert (link["status"], link["suspended_reason"]) == ("suspended", reason)
        assert (await state(world.admin, page_id))["published"] is False

    # An admin publishes while only admins may, then becomes an editor.
    await allow(world, "admins")
    by_admin = await page(world.owner, world.general, "By admin", level_rank=0)
    admin_token = (await publish(world.admin, by_admin["id"]))["link"]["token"]
    await member(world.admin, role="editor")
    await suspended(by_admin["id"], admin_token)

    # An editor publishes while editors may; then only admins may.
    await allow(world, "editors")
    assert (await read(anonymous, admin_token)).status_code == 200
    by_editor = await page(world.owner, world.general, "By editor", level_rank=0)
    editor_token = (await publish(world.editor, by_editor["id"]))["link"]["token"]
    await allow(world, "admins")
    await suspended(by_editor["id"], editor_token, "setting_off")
    await suspended(by_admin["id"], admin_token, "setting_off")
    # For good: who may publish again says so.
    await allow(world, "editors")
    await suspended(by_editor["id"], editor_token, "setting_off")
    await change(world.editor, by_editor["id"], resume=True, confirm=True)
    assert (await read(anonymous, editor_token)).status_code == 200

    # A clearance below the level of the page, or leaving the workspace, stops it too.
    internal = await page(world.owner, world.general, "Internal", level_rank=10)
    internal_token = (await publish(world.editor, internal["id"]))["link"]["token"]
    await member(world.editor, clearance_rank=0)
    await suspended(internal["id"], internal_token)
    assert (await read(anonymous, editor_token)).status_code == 200
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204, removed.text
    await suspended(by_editor["id"], editor_token)

    # Who may publish now takes the link over with a new confirmation; the address stays.
    owner_view = await state(world.owner, by_editor["id"])
    assert (owner_view["can_manage"], owner_view["link"]["token"]) == (True, editor_token)
    await change(world.owner, by_editor["id"], resume=True, confirm=True)
    assert (await read(anonymous, editor_token)).status_code == 200
    link = (await state(world.owner, by_editor["id"]))["link"]
    assert (link["status"], link["suspended_reason"]) == ("active", None)
    assert link["confirmed_by"]["id"] == str(world.owner.id)


async def test_expiry_and_revocation(
    db: AsyncSession, world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    target = await page(world.editor, world.general, level_rank=0)
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    created = await publish(world.editor, target["id"], expires_at=soon)
    token = created["link"]["token"]
    assert created["link"]["url"] == f"http://localhost:5180/share/{token}"

    # Extending the expiry shows the page longer: it needs a confirmation; shortening does not.
    later = (datetime.now(UTC) + timedelta(days=7)).isoformat()
    assert (await change(world.editor, target["id"], 409, expires_at=later))["code"] == (
        "public_link.confirmation_required"
    )
    assert (await change(world.editor, target["id"], 409, expires_at=None))["code"] == (
        "public_link.confirmation_required"
    )
    sooner = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    await change(world.editor, target["id"], expires_at=sooner)

    await db.execute(update(PublicLink).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await db.commit()
    await assert_gone(anonymous, token)
    assert (await state(world.editor, target["id"]))["link"]["status"] == "expired"

    revoked = await world.editor.client.delete(f"/pages/{target['id']}/public-link")
    assert revoked.status_code == 204
    await assert_gone(anonymous, token)
    assert (await state(world.editor, target["id"]))["link"] is None
    assert await db.scalar(select(PublicLink.token_encrypted)) is None
    # A new link has a new token; the old one stays dead.
    fresh = (await publish(world.editor, target["id"]))["link"]["token"]
    assert fresh != token
    assert (await read(anonymous, fresh)).status_code == 200
    await assert_gone(anonymous, token)


async def test_failures_cannot_be_told_apart(
    db: AsyncSession, world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    tokens = {}
    for name in ("expired", "revoked", "suspended", "live"):
        target = await page(world.editor, world.general, name, level_rank=0)
        tokens[name] = ((await publish(world.editor, target["id"]))["link"]["token"], target["id"])
    await db.execute(
        update(PublicLink)
        .where(PublicLink.page_id == uuid.UUID(tokens["expired"][1]))
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    await world.editor.client.delete(f"/pages/{tokens['revoked'][1]}/public-link")
    await level(world.owner, tokens["suspended"][1], 10)
    live = tokens["live"][0]

    responses = [
        await read(anonymous, "x" * 43),
        await read(anonymous, tokens["expired"][0]),
        await read(anonymous, tokens["revoked"][0]),
        await read(anonymous, tokens["suspended"][0]),
        await read(anonymous, live, f"/pages/{uuid.uuid4()}"),
        await read(anonymous, live, "/pages/not-a-uuid"),
        await read(anonymous, live, f"/attachments/{uuid.uuid4()}"),
        await read(anonymous, tokens["suspended"][0], f"/attachments/{uuid.uuid4()}"),
    ]
    shapes = {
        (r.status_code, r.text, tuple(sorted((k, v) for k, v in r.headers.items() if k != "date")))
        for r in responses
    }
    assert len(shapes) == 1
    assert responses[0].json() == GONE


async def test_public_answers_are_not_indexed_cached_or_tied_to_a_session(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    target = await page(world.editor, world.general, level_rank=0)
    token = (await publish(world.editor, target["id"]))["link"]["token"]
    for client in (anonymous, world.owner.client):
        response = await read(client, token)
        assert response.status_code == 200
        assert response.headers["x-robots-tag"] == "noindex, nofollow"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "set-cookie" not in response.headers
    gone = await read(anonymous, "unknown")
    assert gone.headers["x-robots-tag"] == "noindex, nofollow"
    assert gone.headers["cache-control"] == "no-store"
    info = (await state(world.editor, target["id"]))["link"]
    assert (info["view_count"], info["last_viewed_at"] is not None) == (2, True)


async def test_public_reads_are_limited_per_address(
    world: World, anonymous: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(public_limiter, "limit", 3)
    for _ in range(3):
        assert (await read(anonymous, "unknown")).status_code == 404
    throttled = await read(anonymous, "unknown")
    assert throttled.status_code == 429
    assert throttled.json()["code"] == "public_link.throttled"
    assert int(throttled.headers["retry-after"]) >= 1


# --- Audit, listing and secrecy -------------------------------------------------


async def test_changes_are_audited_and_the_token_stays_secret(
    db: AsyncSession, world: World, api: Api, anonymous: AsyncClient, caplog
) -> None:
    await allow(world, "admins")
    root = await page(world.owner, world.general, "Handbook", level_rank=10)
    child = await page(world.owner, world.general, "Child", parent_id=root["id"], level_rank=10)
    created = await publish(world.admin, root["id"])
    token = created["link"]["token"]
    assert created["can_manage"] is True
    await change(world.admin, root["id"], include_subpages=True, confirm=True)
    await level(world.owner, child["id"], 20)
    await level(world.owner, root["id"], 20)
    await change(world.owner, root["id"], resume=True, confirm=True)
    await world.admin.client.delete(f"/pages/{root['id']}/public-link")

    events = await api.audit(world.owner, world.acme)
    actions = [event["action"] for event in events if event["action"].startswith("public_link.")]
    assert actions == [
        "public_link.revoke",
        "public_link.resume",
        "public_link.suspend",
        "public_link.update",
        "public_link.update",
        "public_link.create",
    ]
    created_event = next(e for e in events if e["action"] == "public_link.create")
    assert created_event["actor"]["user_id"] == str(world.admin.id)
    assert created_event["metadata"]["page_id"] == root["id"]
    withdrawn = next(e for e in events if e["metadata"].get("withdrawn_page_ids"))
    assert withdrawn["metadata"]["withdrawn_page_ids"] == [child["id"]]
    stored = json.dumps([row.details for row in await db.scalars(select(AuditEvent))])
    assert token not in stored
    assert "Handbook" not in stored

    # Readers see that the page is public, never the address.
    target = await page(world.owner, world.general, "Public", level_rank=0)
    token = (await publish(world.admin, target["id"]))["link"]["token"]
    for reader in (world.viewer, world.editor):
        seen = await state(reader, target["id"])
        assert (seen["published"], seen["can_manage"]) == (True, False)
        assert (seen["link"]["token"], seen["link"]["url"]) == (None, None)
        assert token not in json.dumps(seen)
    token_client, _ = await api.token(world.admin)
    through_token = (await token_client.get(f"/pages/{target['id']}/public-link")).json()
    assert through_token["link"]["token"] is None
    assert (await state(world.admin, target["id"]))["link"]["token"] == token

    # Tokens never reach the access log.
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"/api/v1/public/shares/{token}/pages/x", "1.1", 200),
        None,
    )
    RedactShareTokens().filter(record)
    assert token not in record.getMessage()
    assert "/public/shares/<token>/pages/x" in record.getMessage()


async def test_admins_list_and_revoke_the_links_of_pages_they_can_open(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    mine = await page(world.editor, world.general, "Team page", level_rank=0)
    await publish(world.editor, mine["id"])
    confidential = await page(world.owner, world.general, "Board", level_rank=30)
    token = (await publish(world.owner, confidential["id"]))["link"]["token"]
    stopped = await page(world.owner, world.general, "Old board", level_rank=30)
    await publish(world.owner, stopped["id"])
    await world.owner.client.delete(f"/pages/{stopped['id']}")

    # The admin's clearance (20) does not cover the board pages: their links, active or
    # suspended, are not listed at all.
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/public-links")
    assert listed.status_code == 200
    rows = listed.json()
    assert [(row["page_title"], row["created_by"]["name"], row["status"]) for row in rows] == [
        ("Team page", "Editor", "active"),
    ]
    assert all("token" not in row for row in rows)
    assert (
        await world.editor.client.get(f"/workspaces/{world.acme}/public-links")
    ).status_code == 403
    by_owner = (await world.owner.client.get(f"/workspaces/{world.acme}/public-links")).json()
    assert [(row["page_title"], row["status"]) for row in by_owner] == [
        ("Old board", "suspended"),
        ("Board", "active"),
        ("Team page", "active"),
    ]

    # Nor can the admin stop a link they cannot see.
    hidden = await world.admin.client.delete(
        f"/workspaces/{world.acme}/public-links/{by_owner[1]['id']}"
    )
    assert (hidden.status_code, hidden.json()["code"]) == (404, "public_link.not_found")
    assert (await read(anonymous, token)).status_code == 200
    revoked = await world.owner.client.delete(
        f"/workspaces/{world.acme}/public-links/{by_owner[1]['id']}"
    )
    assert revoked.status_code == 204
    await assert_gone(anonymous, token)

    revoked = await world.admin.client.delete(
        f"/workspaces/{world.acme}/public-links/{rows[0]['id']}"
    )
    assert revoked.status_code == 204
    assert (await world.admin.client.get(f"/workspaces/{world.acme}/public-links")).json() == []
    other = await world.outsider.client.delete(
        f"/workspaces/{world.acme}/public-links/{by_owner[0]['id']}"
    )
    assert other.status_code == 404


async def test_share_state_and_the_level_change_hook(db: AsyncSession, world: World) -> None:
    await allow(world)
    root = await page(world.editor, world.general, "Root", level_rank=0)
    child = await page(world.editor, world.general, "Child", parent_id=root["id"], level_rank=0)
    assert not await sharing.has_public_link(db, uuid.UUID(child["id"]))
    await publish(world.editor, root["id"], include_subpages=True)
    state_of_child = await sharing.share_state(db, uuid.UUID(child["id"]))
    assert (state_of_child.published, state_of_child.via_page_id, state_of_child.link) == (
        True,
        uuid.UUID(root["id"]),
        None,
    )
    assert await sharing.has_public_link(db, uuid.UUID(child["id"]))
    assert (await state(world.viewer, root["id"]))["link"]["status"] == "active"


async def test_the_level_preview_tells_that_the_page_is_public(world: World) -> None:
    await allow(world)
    published = await page(world.editor, world.general, level_rank=0, title="Menu")
    child = await page(world.editor, world.general, title="Starters", parent_id=published["id"])
    other = await page(world.editor, world.general, level_rank=0, title="Notes")
    await publish(world.editor, published["id"], include_subpages=True)

    def preview_level(page_id: str) -> dict:
        return {"level_rank": 10, "dry_run": True}

    for target, expected in ((published, True), (child, True), (other, False)):
        response = await world.editor.client.put(
            f"/pages/{target['id']}/level", json=preview_level(target["id"])
        )
        assert response.status_code == 200, response.text
        assert response.json()["has_public_link"] is expected, target["title"]


async def test_the_capability_follows_the_instance_switch(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    described = (await api.client().get("/instance")).json()
    assert "public_links" in described["capabilities"]
    monkeypatch.setattr(get_settings(), "public_links_enabled", False)
    described = (await api.client().get("/instance")).json()
    assert "public_links" not in described["capabilities"]


async def test_disabling_sharing_suspends_links_in_project_trash(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    root = await page(world.owner, world.general, "Handbook", level_rank=0)
    token = (await publish(world.owner, root["id"]))["link"]["token"]
    path = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(path, json={"name": "General"})).is_success
    await allow(world, "off")
    await allow(world)
    assert (await world.owner.client.post(f"{path}/restore")).is_success
    assert (await read(anonymous, token)).status_code == 404


# --- Databases --------------------------------------------------------------


def cells_of(view: dict) -> dict[str, dict]:
    return {row["id"]: row["cells"] for group in view["groups"] for row in group["rows"]}


async def test_a_shared_database_shows_its_views_and_rows_with_only_what_the_link_serves(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Roadmap", level_rank=10)
    tickets = await create_database(
        owner, world.general, "Possible tickets", parent_id=host["id"], description="Ideas"
    )
    outside_db = await create_database(owner, world.general, "OutsideInventory")
    outside = await create_row(owner, outside_db, "OutsideRow")
    notes = await add_property(owner, tickets, "Notes", "text")
    stage = await add_property(
        owner, tickets, "Stage", "select", options=[{"name": "Open", "color": "green"}]
    )
    # Named after the database it points at, as the other side of a two-way relation is.
    inventory = await add_property(
        owner, tickets, "OutsideInventory", "relation", database_id=outside_db["id"]
    )
    blocks = await add_property(owner, tickets, "Blocks", "relation", database_id=tickets["id"])
    blocked = await add_property(
        owner,
        tickets,
        "Blocked count",
        "rollup",
        relation_property_id=blocks["id"],
        target_property_id="title",
        function="count",
    )
    assignee = await add_property(owner, tickets, "Assignee", "person")
    contact = await add_property(owner, tickets, "Contact", "email")
    files = await add_property(owner, tickets, "Files", "files")
    attachment = await upload(owner, world.general, 10, name="SecretPlan.png")
    other = await create_row(owner, tickets, "Signup idea")
    high = await create_row(owner, tickets, "HighRow", level_rank=20)
    row = await create_row(
        owner,
        tickets,
        "Login bug",
        values={
            notes["id"]: "Crash on submit",
            stage["id"]: option_id(stage, "Open"),
            inventory["id"]: [outside["id"]],
            blocks["id"]: [other["id"], high["id"]],
            assignee["id"]: [str(owner.id)],
            contact["id"]: "reporter@example.com",
            files["id"]: [attachment],
        },
    )
    await store(row["id"], paragraph(t("RowBodyText")))
    token = (await publish(owner, host["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]
    pending = await create_row(owner, tickets, "PendingRow")

    shown = await read(anonymous, token, f"/pages/{tickets['id']}")
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert body["description"] == "Ideas"
    assert body["row"] is None
    view = body["view"]
    assert body["views"] == [{key: view[key] for key in body["views"][0]}]
    [named] = [column for column in view["columns"] if column["id"] == inventory["id"]]
    assert (named["name"], named["name_hidden"]) == ("", True)
    rows = cells_of(view)
    # Rows above the level of the link, or created after it was confirmed, are not listed.
    assert set(rows) == {row["id"], other["id"]}
    cells = rows[row["id"]]
    assert cells["title"] == [
        {
            "text": "Login bug",
            "target": row["id"],
            "placeholder": False,
            "color": None,
            "status_group": None,
        }
    ]
    assert cells[notes["id"]][0]["text"] == "Crash on submit"
    assert (cells[stage["id"]][0]["text"], cells[stage["id"]][0]["color"]) == ("Open", "green")
    # A relation names only rows the link serves; the rest is one placeholder.
    assert [cell["placeholder"] for cell in cells[inventory["id"]]] == [True]
    assert [
        (cell["text"], cell["target"], cell["placeholder"]) for cell in cells[blocks["id"]]
    ] == [
        ("Signup idea", other["id"], False),
        (None, None, True),
    ]
    for prop in (blocked, assignee, contact, files):
        assert [cell["placeholder"] for cell in cells[prop["id"]]] == [True], prop["name"]

    opened = await read(anonymous, token, f"/pages/{row['id']}")
    assert opened.status_code == 200, opened.text
    detail = opened.json()
    assert (detail["views"], detail["description"]) == (None, None)
    assert "RowBodyText" in json.dumps(detail["content"])
    properties = detail["row"]["cells"]
    assert {column["name"] for column in detail["row"]["columns"]} >= {
        "Notes",
        "Stage",
        "Blocks",
        "Assignee",
    }
    assert properties[notes["id"]][0]["text"] == "Crash on submit"
    assert properties[blocks["id"]] == cells[blocks["id"]]
    for prop in (inventory, blocked, assignee, contact, files):
        assert [cell["placeholder"] for cell in properties[prop["id"]]] == [True], prop["name"]

    root = await read(anonymous, token)
    for response in (shown, opened, root):
        for forbidden in (
            "OutsideRow",
            "OutsideInventory",
            outside["id"],
            outside_db["id"],
            "HighRow",
            high["id"],
            "PendingRow",
            pending["id"],
            "reporter@example.com",
            owner.email,
            str(owner.id),
            "SecretPlan",
            attachment,
            "/public/sites/",
        ):
            assert forbidden not in response.text, forbidden
    await assert_gone(anonymous, token, f"/pages/{pending['id']}")
    await assert_gone(anonymous, token, f"/pages/{high['id']}")


async def test_a_row_shared_without_its_database_shows_no_properties(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    tickets = await create_database(world.owner, world.general, "Tickets", level_rank=10)
    notes = await add_property(world.owner, tickets, "Notes", "text")
    row = await create_row(world.owner, tickets, "Alone", values={notes["id"]: "HiddenNote"})
    token = (await publish(world.owner, row["id"], database_values=True))["link"]["token"]
    response = await read(anonymous, token)
    assert response.status_code == 200, response.text
    assert (response.json()["row"], response.json()["views"]) == (None, None)
    assert "HiddenNote" not in response.text


async def test_database_values_are_public_only_once_a_confirmation_acknowledges_them(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Roadmap", level_rank=10)
    tickets = await create_database(owner, world.general, "Tickets", parent_id=host["id"])
    notes = await add_property(owner, tickets, "Notes", "text")
    row = await create_row(owner, tickets, "Login bug", values={notes["id"]: "PrivateNote"})
    assert (await preview(owner, host["id"], include_subpages=True))["databases"] == 1
    # As a client that never showed the database values, or a link confirmed before them.
    token = (await publish(owner, host["id"], include_subpages=True))["link"]["token"]

    database_page = await read(anonymous, token, f"/pages/{tickets['id']}")
    assert database_page.status_code == 200, database_page.text
    shown = database_page.json()
    assert (shown["views"], shown["view"], shown["description"]) == (None, None, None)
    assert row["id"] in {node["id"] for node in shown["pages"]}
    row_page = await read(anonymous, token, f"/pages/{row['id']}")
    assert row_page.json()["row"] is None
    view_id = (await owner.client.get(f"/databases/{tickets['id']}/views")).json()[0]["id"]
    await assert_gone(anonymous, token, f"/pages/{tickets['id']}/views/{view_id}")
    for response in (database_page, row_page):
        assert "PrivateNote" not in response.text
    assert (await state(owner, host["id"]))["link"]["pending_database_values"] is True

    await change(owner, host["id"], resume=True, confirm=True)
    assert (await state(owner, host["id"]))["link"]["pending_database_values"] is True
    assert (await read(anonymous, token, f"/pages/{tickets['id']}")).json()["view"] is None
    await change(owner, host["id"], resume=True, confirm=True, database_values=True)
    assert (await state(owner, host["id"]))["link"]["pending_database_values"] is False
    confirmed = (await read(anonymous, token, f"/pages/{tickets['id']}")).json()
    assert cells_of(confirmed["view"])[row["id"]][notes["id"]][0]["text"] == "PrivateNote"
    other = await read(anonymous, token, f"/pages/{tickets['id']}/views/{view_id}")
    assert other.status_code == 200, other.text


async def test_a_rollup_reads_only_the_values_a_view_shows(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Budget", level_rank=10)
    costs = await create_database(owner, world.general, "Costs", parent_id=host["id"])
    amount = await add_property(owner, costs, "Amount", "number")
    shown = await create_row(owner, costs, "Shown cost", values={amount["id"]: 5})
    secret = await create_row(owner, costs, "Secret cost", values={amount["id"]: 4242424242})
    database = (await owner.client.get(f"/databases/{costs['id']}")).json()
    view = database["views"][0]
    # The only view of the costs leaves the secret cost out.
    filtered = await owner.client.patch(
        f"/database-views/{view['id']}",
        json={
            "config": {
                "filter": {"property": "title", "operator": "equals", "value": "Shown cost"}
            },
            "filter_revision": view["filter_revision"],
            "schema_version": database["schema_version"],
        },
    )
    assert filtered.status_code == 200, filtered.text
    orders = await create_database(owner, world.general, "Orders", parent_id=host["id"])
    relation = await add_property(owner, orders, "Costs", "relation", database_id=costs["id"])
    total = await add_property(
        owner,
        orders,
        "Total",
        "rollup",
        relation_property_id=relation["id"],
        target_property_id=amount["id"],
        function="sum",
    )
    visible = await create_row(
        owner, orders, "Visible order", values={relation["id"]: [shown["id"]]}
    )
    hidden = await create_row(
        owner, orders, "Hidden order", values={relation["id"]: [secret["id"]]}
    )
    token = (await publish(owner, host["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]

    listed = await read(anonymous, token, f"/pages/{orders['id']}")
    assert listed.status_code == 200, listed.text
    rows = cells_of(listed.json()["view"])
    assert rows[visible["id"]][total["id"]][0]["text"] == "5"
    assert [cell["placeholder"] for cell in rows[hidden["id"]][total["id"]]] == [True]
    opened = await read(anonymous, token, f"/pages/{hidden['id']}")
    assert [cell["placeholder"] for cell in opened.json()["row"]["cells"][total["id"]]] == [True]
    for response in (listed, opened):
        assert "4242424242" not in response.text


async def test_boards_and_lists_without_card_properties_still_list_their_rows(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Roadmap", level_rank=10)
    tickets = await create_database(owner, world.general, "Tickets", parent_id=host["id"])
    stage = await add_property(owner, tickets, "Stage", "status")
    first_option = stage["config"]["options"][0]
    row = await create_row(owner, tickets, "Login bug", values={stage["id"]: first_option["id"]})
    created = {}
    for layout, config in (
        ("board", {"group_by": stage["id"], "visible_properties": [], "row_open": "full"}),
        ("list", {"visible_properties": [], "row_open": "side"}),
    ):
        response = await owner.client.post(
            f"/databases/{tickets['id']}/views",
            json={"name": layout, "layout": layout, "config": config},
        )
        assert response.status_code == 201, response.text
        created[layout] = response.json()["id"]
    token = (await publish(owner, host["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]

    listed = (await read(anonymous, token, f"/pages/{tickets['id']}")).json()
    assert {view["id"] for view in listed["views"]} >= set(created.values())
    opened = {view["id"]: view["row_open"] for view in listed["views"]}
    assert (opened[created["board"]], opened[created["list"]]) == ("full", "side")
    assert opened[listed["views"][0]["id"]] == "center"
    board = (
        await read(anonymous, token, f"/pages/{tickets['id']}/views/{created['board']}")
    ).json()
    # Its grouping is not among its columns: the board lists its rows without groups.
    assert [column["id"] for column in board["columns"]] == ["title"]
    assert [group["name"] for group in board["groups"]] == [None]
    assert set(cells_of(board)) == {row["id"]}
    assert first_option["name"] not in json.dumps(board)
    lists = (await read(anonymous, token, f"/pages/{tickets['id']}/views/{created['list']}")).json()
    assert [column["id"] for column in lists["columns"]] == ["title"]
    assert set(cells_of(lists)) == {row["id"]}
    # A view of another database, or of none, is not served.
    await assert_gone(anonymous, token, f"/pages/{host['id']}/views/{created['list']}")
    await assert_gone(anonymous, token, f"/pages/{tickets['id']}/views/{uuid.uuid4()}")


async def test_a_database_without_a_stored_schema_lists_its_rows_by_title(
    world: World, anonymous: AsyncClient
) -> None:
    await allow(world)
    owner = world.owner
    host = await page(owner, world.general, "Roadmap", level_rank=10)
    bare = await page(owner, world.general, "Bare", kind="database", parent_id=host["id"])
    row = await page(owner, world.general, "Loose row", kind="row", parent_id=bare["id"])
    token = (await publish(owner, host["id"], include_subpages=True, database_values=True))["link"][
        "token"
    ]
    shown = (await read(anonymous, token, f"/pages/{bare['id']}")).json()
    assert [view["columns"][0]["type"] for view in shown["views"]] == ["title"]
    assert cells_of(shown["view"])[row["id"]]["title"][0]["text"] == "Loose row"
