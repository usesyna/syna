"""HTML pages use the page scope; only sandboxed responses serve executable source."""

import asyncio
import uuid

from httpx import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.db import SessionLocal
from syna.html_pages.document import decode
from syna.mcp import content
from syna.pages.models import Page, PageKind
from syna.search import service as retrieval
from syna.sharing.limits import public_limiter

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .migration_support import run_migration
from .search_support import search
from .test_mcp import token
from .test_page_memory import mirror_of, run_job
from .test_pages import create
from .test_sharing import allow, store
from .test_sites import PUBLIC, publish

SOURCE = """<!doctype html>
<html><head><title>Document title</title>
<style>.styletoken { color: navy; }</style></head>
<body><h1>Orchard &amp; café</h1><p>Harvest <em>calendar</em></p>
<script>console.log('scripttoken')</script><!-- commenttoken -->
<template>templatetoken</template><div hidden><div>hiddentoken</div></div></body></html>"""
NEXT_SOURCE = "<p>Updated orchard</p>"
SANDBOX_FLAGS = {
    "allow-scripts",
    "allow-popups",
    "allow-popups-to-escape-sandbox",
    "allow-forms",
    "allow-modals",
    "allow-downloads",
}


def check_document(response: Response, html: str) -> None:
    assert response.status_code == 200, response.text
    assert response.text == html
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    csp = {
        name: values
        for rule in response.headers["content-security-policy"].split(";")
        if (tokens := rule.split())
        for name, *values in [tokens]
    }
    assert set(csp["sandbox"]) == SANDBOX_FLAGS
    assert csp["frame-ancestors"] == ["'self'"]
    assert csp["frame-src"] == ["'none'"]
    assert csp["object-src"] == ["'none'"]
    assert {"http:", "https:"} <= set(csp["script-src"])
    assert {"http:", "https:"} <= set(csp["connect-src"])
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"


async def test_document_permissions_and_tree(world: World, api: Api) -> None:
    editor = world.editor.client
    viewer = world.viewer.client
    parent = await create(world.editor, world.general, "Home", level_rank=0)
    page = await create(world.editor, world.general, "Orchard", parent_id=parent["id"], kind="html")
    key = page["id"]
    source_url, doc_url = f"/html-pages/{key}/source", f"/html-pages/{key}/document"
    assert page["level_rank"] == 0
    assert (await viewer.get(f"/pages/{parent['id']}/children")).json()[0]["kind"] == "html"
    assert (await viewer.get(source_url)).json() == {"html": "", "revision": 0}
    assert (
        await viewer.put(source_url, json={"html": SOURCE, "base_revision": 0})
    ).status_code == 403
    saved = await editor.put(source_url, json={"html": SOURCE, "base_revision": 0})
    assert saved.json() == {"html": SOURCE, "revision": 1}

    check_document(await viewer.get(doc_url), SOURCE)
    assert (await api.client().get(doc_url)).status_code == 401
    assert (await world.outsider.client.get(doc_url)).status_code == 404
    for headers in (
        {"origin": "null"},
        {"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"},
    ):
        denied = await viewer.get(source_url, headers=headers)
        assert denied.status_code == 403
        assert denied.json()["code"] == "auth.cross_site_request"
        assert SOURCE not in denied.text
    assert (await viewer.get(doc_url, headers={"sec-fetch-site": "same-origin"})).status_code == 200
    assert (await editor.get(f"/html-pages/{parent['id']}/document")).status_code == 404
    assert (
        await editor.put(f"/pages/{key}/content", json={"text": "Blocked", "base_version": 1})
    ).status_code == 409

    copied = await editor.post(f"/pages/{key}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    assert copied.json()["kind"] == "html"
    copy_url = f"/html-pages/{copied.json()['id']}/document"
    check_document(await viewer.get(copy_url), SOURCE)

    assert (await editor.put(f"/pages/{key}/level", json={"level_rank": 10})).status_code == 200
    assert (await viewer.get(doc_url)).status_code == 404
    assert (await viewer.get(source_url)).status_code == 404
    assert (await viewer.get(copy_url)).status_code == 404
    listing = await viewer.get(f"/projects/{world.general}/html-pages")
    assert listing.status_code == 200, listing.text
    assert listing.json() == []
    assert (await editor.delete(f"/pages/{key}")).status_code == 204
    assert (await editor.get(doc_url)).status_code == 404
    assert (await editor.post(f"/pages/{key}/restore")).status_code == 200
    check_document(await editor.get(doc_url), SOURCE)

    private = await create(world.editor, world.general, "Private", kind="html", private=True)
    private_url = f"/html-pages/{private['id']}/document"
    check_document(await editor.get(private_url), "")
    assert (await world.owner.client.get(private_url)).status_code == 404


async def test_source_size_concurrency_and_history(world: World, monkeypatch) -> None:
    editor = world.editor.client
    page = await create(world.editor, world.general, kind="html")
    key = page["id"]
    source_url = f"/html-pages/{key}/source"
    revisions_url = f"/pages/{key}/revisions"
    assert (
        await editor.put(source_url, json={"html": SOURCE, "base_revision": 0})
    ).status_code == 200
    (first,) = (await editor.get(revisions_url)).json()
    assert (await editor.get(f"{revisions_url}/{first['id']}")).json()["html"] == SOURCE
    assert first["kind"] == "auto"

    writes = await asyncio.gather(
        *(
            editor.put(source_url, json={"html": html, "base_revision": 1})
            for html in (NEXT_SOURCE, "<p>Other edit</p>")
        )
    )
    assert sorted(response.status_code for response in writes) == [200, 409]
    refused = next(response for response in writes if response.status_code == 409)
    assert refused.json()["params"]["current_version"] == 2
    unchanged = (await editor.get(source_url)).json()

    with monkeypatch.context() as patch:
        patch.setattr(get_settings(), "html_page_max_bytes", 3)
        too_large = await editor.put(source_url, json={"html": "éé", "base_revision": 2})
        assert too_large.status_code == 413
        assert too_large.json()["code"] == "html_page.too_large"
        assert (await editor.get(source_url)).json() == unchanged

    restored = await editor.post(f"{revisions_url}/{first['id']}/restore")
    assert restored.status_code == 201, restored.text
    assert restored.json()["kind"] == "restore"
    assert (await editor.get(source_url)).json() == {"html": SOURCE, "revision": 3}
    history = (await editor.get(revisions_url)).json()
    before_restore = await editor.get(f"{revisions_url}/{history[1]['id']}")
    assert before_restore.json()["html"] == unchanged["html"]


async def test_visible_text_is_grounded_at_the_page_level(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Calendar", kind="html")
    key = page["id"]
    response = await world.editor.client.put(
        f"/html-pages/{key}/source", json={"html": SOURCE, "base_revision": 0}
    )
    assert response.status_code == 200, response.text
    await run_job(key)
    mirror = await mirror_of(db, key)
    assert mirror is not None
    assert mirror.body == "Orchard & café\nHarvest calendar"
    assert mirror.level_rank == page["level_rank"]
    assert any(
        hit["page_id"] == key for hit in (await search(world.editor.client, "Orchard"))["hits"]
    )
    assert (await search(world.editor.client, "scripttoken"))["hits"] == []
    assert (await search(world.viewer.client, "Orchard"))["hits"] == []
    assert await retrieval.retrieve(db, world.editor.principal, "Orchard", within_ceiling=False)
    assert not await retrieval.retrieve(db, world.viewer.principal, "Orchard", within_ceiling=False)


async def test_public_document_and_embed_follow_the_confirmed_site(world: World, api: Api) -> None:
    public_limiter.clear()
    await allow(world)
    editor = world.editor.client
    anon = api.client()
    home = await create(world.editor, world.general, "Home", level_rank=0)
    page = await create(world.editor, world.general, "Demo", kind="html", parent_id=home["id"])
    hidden = await create(
        world.editor, world.general, "Hidden demo", kind="html", parent_id=home["id"]
    )
    key = page["id"]
    saved = await editor.put(f"/html-pages/{key}/source", json={"html": SOURCE, "base_revision": 0})
    assert saved.status_code == 200, saved.text

    await store(
        home["id"],
        *(
            {
                "type": "blockContainer",
                "attrs": {"id": item["id"]},
                "content": [
                    {
                        "type": "htmlPage",
                        "attrs": {"htmlPageId": item["id"], "height": 480},
                    }
                ],
            }
            for item in (page, hidden)
        ),
    )
    url = f"{PUBLIC}/html-pages/{key}/document"
    assert (await anon.get(url)).status_code == 404
    await publish(world, root_id=home["id"], excluded_ids=[hidden["id"]])
    check_document(await anon.get(url), SOURCE)
    assert (await anon.get(f"{PUBLIC}/html-pages/{hidden['id']}/document")).status_code == 404
    public = await anon.get(f"{PUBLIC}/items/{home['id']}")
    assert public.status_code == 200, public.text
    assert public.json()["content"]["content"][0]["content"][0]["content"][0] == {
        "type": "siteEmbed",
        "attrs": {"pageId": key, "height": 480},
    }
    assert hidden["id"] not in public.text
    assert SOURCE not in public.text
    assert (await anon.get(f"{PUBLIC}/items/{key}")).json()["html_revision"] == 1
    results = await anon.get(f"{PUBLIC}/search", params={"q": "Harvest"})
    assert [hit["id"] for hit in results.json()] == [key]
    await publish(world, root_id=key)
    check_document(await anon.get(url), SOURCE)
    assert (await editor.put(f"/pages/{key}/level", json={"level_rank": 10})).status_code == 200
    assert (await anon.get(url)).status_code == 404
    public_limiter.clear()


async def test_mcp_html_tools_use_permissions_and_agent_revisions(world: World, api: Api) -> None:
    async with connect(await token(api, world.editor)) as client:
        created = await ok(
            client,
            "create_html_page",
            project_id=world.general,
            title="Demo",
            html=SOURCE,
            level_rank=10,
        )
        key = created.data["id"]
        read = await ok(client, "get_html_page", id=key)
        assert read.data["html"] == SOURCE
        assert read.data["revision"] == 1
        for base, code in [(None, "request.invalid"), (0, "page.version_conflict")]:
            refused = await call(
                client, "update_html_page", id=key, html=NEXT_SOURCE, base_revision=base
            )
            assert refused.error["code"] == code
        saved = await ok(client, "update_html_page", id=key, html=NEXT_SOURCE, base_revision=1)
        assert saved.data["revision"] == 2

    versions = (await world.editor.client.get(f"/pages/{key}/revisions")).json()
    assert [row["agent"] for row in versions] == ["mcp", "mcp"]
    async with connect(await token(api, world.viewer)) as client:
        assert (await call(client, "get_html_page", id=key)).error["code"] == "page.not_found"
        assert (await call(client, "update_html_page", id=key, html="", base_revision=2)).is_error


async def test_revision_retains_its_level_after_current_html_is_lowered(world: World) -> None:
    editor = world.editor.client
    page = await create(world.editor, world.general, kind="html", level_rank=10)
    key = page["id"]
    page_url = f"/pages/{key}"
    source_url = f"/html-pages/{key}/source"
    history = f"{page_url}/revisions"
    for revision, html in enumerate((SOURCE, NEXT_SOURCE)):
        saved = await editor.put(source_url, json={"html": html, "base_revision": revision})
        assert saved.status_code == 200, saved.text
    (first,) = (await editor.get(history)).json()
    lowered = await editor.put(
        f"{page_url}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    viewer = world.viewer.client
    check_document(await viewer.get(f"/html-pages/{key}/document"), NEXT_SOURCE)
    assert (await viewer.get(history)).json() == []
    assert (await viewer.get(f"{history}/{first['id']}")).status_code == 404

    restored = await editor.post(f"{history}/{first['id']}/restore")
    assert restored.status_code == 201, restored.text
    assert (await editor.get(page_url)).json()["level_rank"] == 10
    assert (await viewer.get(source_url)).status_code == 404
    assert (await editor.get(source_url)).json()["html"] == SOURCE


async def test_html_migration_downgrades_without_discarding_the_source(world: World) -> None:
    page = await create(world.editor, world.general, kind="html")
    page_id = uuid.UUID(page["id"])
    saved = await world.editor.client.put(
        f"/html-pages/{page_id}/source", json={"html": SOURCE, "base_revision": 0}
    )
    assert saved.status_code == 200, saved.text

    await run_migration("f1b3280c4a6d", downgrade=True)
    try:
        async with SessionLocal() as session:
            state, kind = (
                await session.execute(select(Page.state, Page.kind).where(Page.id == page_id))
            ).one()
            assert kind is PageKind.DOC
            assert decode(state) == SOURCE
    finally:
        await run_migration("f1b3280c4a6d")


def test_mcp_markdown_round_trips_html_embed_and_its_height() -> None:
    target = uuid.uuid4()
    markdown = f"[Demo](syna://html-page/{target}/height/480)"
    snapshot = content.from_markdown(markdown)
    assert content.references(snapshot) == (set(), {target})
    assert content.to_markdown(snapshot, {}, {target: "Demo"}).strip() == markdown
    assert str(target) not in content.to_markdown(snapshot, {}, {})
