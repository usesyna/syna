"""Quick capture: the personal inbox, its credentials, reading pages and filing.

Acme's General project has the default level 10: owner (everything), admin
(20), editor (10), viewer (0).
"""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import UserSession
from syna.capture import service
from syna.capture.extract import readable
from syna.capture.models import Capture, CaptureToken, FetchState
from syna.memory.models import MemoryItem
from syna.pages.models import Page

from .bot_support import bot_token, install_bot
from .conftest import Api, World
from .messaging import create_channel
from .test_guests import invite_guest
from .test_two_step import enrol
from .test_two_step_domains import require_two_step

ARTICLE = """<!doctype html><html><head><title>Ignored title</title>
<meta property="og:title" content="Release notes 4.2"><script>var tracking = 1;</script>
<style>body { color: red }</style></head><body>
<header><a href="/">Home</a> Menu</header><nav><a href="/a">Products</a></nav>
<div role="navigation">Breadcrumbs</div>
<article><h1>Release notes</h1><p>The importer now keeps attachments and links.</p>
<p>Search understands Italian stems.</p>{filler}</article>
<aside>Related posts</aside><footer>Copyright</footer><form>Subscribe</form>
</body></html>"""


def page_html() -> str:
    return ARTICLE.replace("{filler}", "<p>" + "More details. " * 20 + "</p>")


async def capture(sender: httpx.AsyncClient, expect: int = 201, **fields) -> dict:
    response = await sender.post("/capture", json=fields)
    assert response.status_code == expect, response.text
    return response.json()


async def inbox(client: httpx.AsyncClient) -> list[dict]:
    response = await client.get("/capture/inbox")
    assert response.status_code == 200, response.text
    return response.json()


async def fetch_with(db: AsyncSession, capture_id: str, handler) -> Capture:
    await service.run_fetch(db, uuid.UUID(capture_id), transport=httpx.MockTransport(handler))
    await db.commit()
    return await db.get_one(Capture, uuid.UUID(capture_id), populate_existing=True)


# --- Extraction --------------------------------------------------------------


def test_the_readable_text_leaves_out_scripts_navigation_and_boilerplate() -> None:
    page = readable(page_html())

    assert page.title == "Release notes 4.2"
    assert page.text.startswith("Release notes\nThe importer now keeps attachments and links.")
    for noise in ("tracking", "color", "Menu", "Products", "Breadcrumbs", "Related", "Copyright"):
        assert noise not in page.text
    assert readable("<title> A  page </title><p>Short</p>").title == "A page"
    assert readable("<p>Only <b>body</b></p><nav>x</nav>").text == "Only body"


# --- The inbox --------------------------------------------------------------


async def test_a_capture_is_private_to_its_owner(world: World) -> None:
    editor, admin, owner = world.editor.client, world.admin.client, world.owner.client
    created = await capture(
        editor,
        url="https://example.com/post",
        title="Interesting post",
        text="A selected sentence.",
        note="Read later",
        client="bookmarklet",
    )

    assert created["fetch"] == {"state": None, "error": None}
    assert created["excerpt"] == "A selected sentence."
    assert [item["id"] for item in await inbox(editor)] == [created["id"]]
    for other in (admin, owner):
        assert await inbox(other) == []
        url = f"/capture/{created['id']}"
        assert (await other.get(url)).status_code == 404
        assert (await other.patch(url, json={"title": "Mine"})).status_code == 404
        assert (await other.delete(url)).status_code == 404
        filed = await other.post(f"{url}/file", json={"project_id": world.general})
        assert filed.status_code == 404

    edited = await editor.patch(f"/capture/{created['id']}", json={"note": "", "title": "Better"})
    assert (edited.json()["title"], edited.json()["note"]) == ("Better", None)
    assert (await editor.delete(f"/capture/{created['id']}")).status_code == 204
    assert await inbox(editor) == []


async def test_something_must_be_captured(world: World) -> None:
    response = await capture(world.editor.client, 422, note="  ")
    assert response["code"] == "capture.empty"
    await capture(world.editor.client, 422, url="javascript:alert(1)")


async def test_capture_tokens_only_add_to_the_inbox(
    api: Api, anonymous: httpx.AsyncClient, world: World
) -> None:
    editor = world.editor.client
    response = await editor.post("/capture/tokens", json={"name": "Phone"})
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["token"].startswith("syna_cap_")
    by_token = api.client(headers={"Authorization": f"Bearer {created['token']}"})

    added = await capture(by_token, text="From the phone", client="share")

    assert [item["id"] for item in await inbox(editor)] == [added["id"]]
    assert (await by_token.get("/capture/inbox")).status_code == 401
    assert (await by_token.get("/auth/me")).status_code == 401
    assert (await by_token.get(f"/workspaces/{world.acme}")).status_code == 401
    assert (await by_token.post("/capture/tokens", json={"name": "x"})).status_code == 401
    [listed] = (await editor.get("/capture/tokens")).json()
    assert listed["last_used_at"] is not None
    assert "token" not in listed

    assert (await editor.delete(f"/capture/tokens/{created['id']}")).status_code == 204
    assert (await capture(by_token, 401, text="Again"))["code"] == "auth.invalid_token"
    [event] = await api.audit(world.owner, action="capture_token.create")
    assert event["metadata"] == {"name": "Phone"}
    [event] = await api.audit(world.owner, action="capture_token.revoke")
    assert event["metadata"] == {"name": "Phone"}
    assert event["actor"]["user_id"] == str(world.editor.id)

    pat_client, _ = await api.token(world.editor)
    await capture(pat_client, text="From a script")
    read_only, _ = await api.token(world.editor, read_only=True)
    await capture(read_only, 403, text="Refused")
    assert (await pat_client.get("/capture/inbox")).status_code == 403
    assert (await pat_client.post("/capture/tokens", json={"name": "x"})).status_code == 403
    await capture(anonymous, 401, text="Nobody")


async def test_bots_and_guests_capture_nothing(api: Api, db: AsyncSession, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    bot = await install_bot(world.admin, world.acme)
    as_bot, _ = await bot_token(api, world.admin, bot)

    by_guest = await guest.client.post("/capture", json={"text": "kept by a guest"})
    by_bot = await as_bot.post("/capture", json={"text": "kept by a bot"})

    assert (by_guest.status_code, by_guest.json()["code"]) == (403, "permission.guest_not_allowed")
    assert (by_bot.status_code, by_bot.json()["code"]) == (401, "bot.not_allowed")
    assert await db.scalar(select(func.count()).select_from(Capture)) == 0


async def test_the_bookmarklet_opens_the_capture_page_of_this_instance(world: World) -> None:
    response = await world.editor.client.get("/capture/bookmarklet")

    assert response.status_code == 200
    body = response.json()
    assert body["capture_url"] == "http://localhost:5180/capture/new"
    assert body["source"].startswith("javascript:")
    assert "http://localhost:5180/capture/new?url=" in body["source"]
    assert "syna_cap_" not in body["source"]


# --- Reading the page -------------------------------------------------------


async def test_a_link_alone_is_read_in_the_background(db: AsyncSession, world: World) -> None:
    created = await capture(world.editor.client, url="https://example.com/notes")

    assert created["fetch"]["state"] == "pending"
    jobs = await db.execute(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'capture.fetch_page'")
    )
    assert [row.args for row in jobs] == [{"capture_id": created["id"]}]

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/notes":
            return httpx.Response(301, headers={"location": "/notes/v2"})
        return httpx.Response(
            200, headers={"content-type": "text/html; charset=utf-8"}, text=page_html()
        )

    stored = await fetch_with(db, created["id"], handler)

    assert seen == ["https://example.com/notes", "https://example.com/notes/v2"]
    assert stored.fetch_state is FetchState.DONE
    assert stored.page_title == "Release notes 4.2"
    assert "Search understands Italian stems." in stored.page_text
    [listed] = await inbox(world.editor.client)
    assert listed["title"] == "Release notes 4.2"
    assert listed["excerpt"].startswith("Release notes The importer")


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (
            httpx.Response(302, headers={"location": "https://169.254.169.254/latest"}),
            "private network",
        ),
        (httpx.Response(302, headers={"location": "http://example.org/"}), "https"),
        (
            httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF"),
            "not a web page",
        ),
        (
            httpx.Response(
                200, headers={"content-type": "text/html"}, content=b"<p>" + b"x" * (3 * 2**20)
            ),
            "larger than 2 MB",
        ),
        (httpx.Response(404, headers={"content-type": "text/html"}), "error (404)"),
    ],
)
async def test_pages_that_cannot_be_read_say_why(
    db: AsyncSession, world: World, response: httpx.Response, error: str
) -> None:
    created = await capture(world.editor.client, url="https://example.com/start")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return response

    stored = await fetch_with(db, created["id"], handler)

    assert stored.fetch_state is FetchState.FAILED
    assert error in stored.fetch_error
    assert stored.page_text is None
    assert calls == ["https://example.com/start"]

    retried = await world.editor.client.post(f"/capture/{created['id']}/fetch")
    assert retried.json()["fetch"] == {"state": "pending", "error": None}


async def test_too_many_redirects_and_unreachable_sites(db: AsyncSession, world: World) -> None:
    looping = await capture(world.editor.client, url="https://example.com/loop")
    down = await capture(world.editor.client, url="https://example.com/down")

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/loop"})

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert "too many" in (await fetch_with(db, looping["id"], loop)).fetch_error
    assert "could not be reached" in (await fetch_with(db, down["id"], unreachable)).fetch_error


# --- Filing -----------------------------------------------------------------


async def test_filing_as_a_note_follows_the_level_rules(db: AsyncSession, world: World) -> None:
    editor = world.editor.client
    created = await capture(
        editor, url="https://example.com/a", title="Vendor terms", text="Net 30 days.", note="Ask"
    )
    url = f"/capture/{created['id']}/file"

    above = await editor.post(url, json={"project_id": world.general, "level_rank": 20})
    assert above.status_code == 403
    assert (await editor.post(url, json={"project_id": world.secret})).status_code == 404
    viewer_capture = await capture(world.viewer.client, text="Viewer note")
    refused = await world.viewer.client.post(
        f"/capture/{viewer_capture['id']}/file", json={"project_id": world.general}
    )
    assert refused.status_code == 403
    assert len(await inbox(editor)) == 1

    filed = await editor.post(url, json={"project_id": world.general, "level_rank": 0})

    assert filed.status_code == 200, filed.text
    body = filed.json()
    assert (body["file_as"], body["page_id"]) == ("note", None)
    item = await db.get_one(MemoryItem, uuid.UUID(body["item_id"]))
    assert (item.title, item.url, item.level_rank) == ("Vendor terms", "https://example.com/a", 0)
    assert item.body == "Ask\n\n> Net 30 days."
    assert item.client_name == "capture"
    assert (await world.viewer.client.get(f"/memory/items/{item.id}")).status_code == 200
    assert await inbox(editor) == []


async def test_filing_as_a_page(db: AsyncSession, world: World) -> None:
    editor = world.editor.client
    created = await capture(editor, url="https://example.com/b")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, text=page_html())

    await fetch_with(db, created["id"], handler)

    filed = await editor.post(
        f"/capture/{created['id']}/file", json={"project_id": world.general, "file_as": "page"}
    )

    assert filed.status_code == 200, filed.text
    page = await db.scalar(
        select(Page)
        .where(Page.id == uuid.UUID(filed.json()["page_id"]))
        .execution_options(populate_existing=True)
    )
    assert (page.title, page.level_rank) == ("Release notes 4.2", 10)
    opened = await world.viewer.client.get(f"/pages/{page.id}")
    assert opened.status_code == 404
    content = await editor.get(f"/pages/{page.id}")
    assert content.status_code == 200
    stored_text = await db.scalar(
        select(Page.content_text)
        .where(Page.id == page.id)
        .execution_options(populate_existing=True)
    )
    assert stored_text.startswith("Source: https://example.com/b\nRelease notes")
    assert await inbox(editor) == []


async def test_capture_tokens_follow_the_rules_of_every_token(
    api: Api, db: AsyncSession, world: World
) -> None:
    editor = world.editor.client
    await enrol(world.editor)
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    late = await editor.post("/capture/tokens", json={"name": "Phone"})
    assert (late.status_code, late.json()["code"]) == (403, "auth.two_step_confirmation_required")

    await db.execute(update(UserSession).values(two_step_at=datetime.now(UTC)))
    await db.commit()
    created = (await editor.post("/capture/tokens", json={"name": "Phone"})).json()
    by_token = api.client(headers={"Authorization": f"Bearer {created['token']}"})
    await capture(by_token, text="Before")

    # Deactivating the account revokes its capture tokens, for good.
    url = f"/instance/users/{world.editor.id}"
    assert (await world.owner.client.patch(url, json={"is_active": False})).status_code == 200
    assert (await world.owner.client.patch(url, json={"is_active": True})).status_code == 200
    assert (await capture(by_token, 401, text="After"))["code"] == "auth.invalid_token"
    assert await db.scalar(select(func.count()).select_from(CaptureToken)) == 0


async def test_capture_bodies_have_their_own_small_limit(world: World) -> None:
    huge = "x" * (service.MAX_BODY_BYTES + 1)
    response = await world.editor.client.post(
        "/capture", content=huge, headers={"Content-Type": "application/json"}
    )
    assert (response.status_code, response.json()["code"]) == (413, "request.too_large")
    assert response.json()["params"] == {"limit_mb": 1}
    # The longest accepted capture fits.
    await capture(world.editor.client, text="é" * 50_000, note='"' * 10_000)


async def test_filing_into_a_workspace_that_requires_two_step(world: World) -> None:
    await require_two_step(world)
    added = await capture(world.editor.client, text="Meeting notes")

    held = await world.editor.client.post(
        f"/capture/{added['id']}/file", json={"project_id": world.general}
    )

    assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
    assert [item["id"] for item in await inbox(world.editor.client)] == [added["id"]]
