"""Quick capture: the personal inbox, its credentials, reading pages and filing.

Acme's General project has the default level 10: owner (everything), admin
(20), editor (10), viewer (0).
"""

import asyncio
import ipaddress
import threading
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.auth.models import UserSession
from syna.capture import service
from syna.capture import tasks as capture_tasks
from syna.capture.extract import Readable, TooComplex, readable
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


@pytest.fixture(autouse=True)
def _no_earlier_captures() -> None:
    service.hourly_limiter.clear()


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


def test_unclosed_paragraphs_and_list_items_do_not_pile_up() -> None:
    items = "".join(f"<li>Item {number}" for number in range(2000))
    page = readable(f"<p>First<p>Second<ul>{items}</ul><p>After the list")

    assert page.text.startswith("First\nSecond\nItem 0\nItem 1\n")
    assert page.text.endswith("Item 1999\nAfter the list")


def test_pathological_pages_are_refused_in_linear_time() -> None:
    nested = "<b>a" * (service.MAX_PAGE_BYTES // 4)
    unmatched = "<div>" * 500 + "</a>" * (service.MAX_PAGE_BYTES // 4)

    for html in (nested, unmatched):
        started = time.perf_counter()
        with pytest.raises(TooComplex):
            readable(html)
        # Quadratic work took hours on the first and minutes on the second.
        assert time.perf_counter() - started < 5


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
        (httpx.Response(302, headers={"location": "http://10.0.0.1/admin"}), "private network"),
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


async def test_plain_http_links_are_read_under_the_same_rules(
    db: AsyncSession, world: World
) -> None:
    created = await capture(world.editor.client, url="http://example.org/notes")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/notes":
            return httpx.Response(301, headers={"location": "http://example.org/v2"})
        return httpx.Response(200, headers={"content-type": "text/html"}, text=page_html())

    stored = await fetch_with(db, created["id"], handler)

    assert stored.fetch_state is FetchState.DONE
    assert seen == ["http://example.org/notes", "http://example.org/v2"]
    assert stored.page_title == "Release notes 4.2"


async def test_plain_http_never_reaches_a_private_address(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received.append(await reader.readuntil(b"\r\n\r\n"))
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def loopback(host: str, port: int) -> list:
        return [ipaddress.ip_address("127.0.0.1")]

    monkeypatch.setattr(net, "_resolve", loopback)
    async with server:
        # The real guarded transport: the name resolves to the loopback.
        page = await capture(world.editor.client, url=f"http://intranet.example.com:{port}/")
        await service.run_fetch(db, uuid.UUID(page["id"]))
        await db.commit()
    stored = await db.get_one(Capture, uuid.UUID(page["id"]), populate_existing=True)

    assert stored.fetch_state is FetchState.FAILED
    assert "private network" in stored.fetch_error
    assert received == []


async def test_too_many_redirects_and_unreachable_sites(db: AsyncSession, world: World) -> None:
    looping = await capture(world.editor.client, url="https://example.com/loop")
    down = await capture(world.editor.client, url="https://example.com/down")

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/loop"})

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert "too many" in (await fetch_with(db, looping["id"], loop)).fetch_error
    assert "could not be reached" in (await fetch_with(db, down["id"], unreachable)).fetch_error


async def test_a_page_too_complex_to_read_fails_calmly(db: AsyncSession, world: World) -> None:
    created = await capture(world.editor.client, url="https://example.com/deep")

    def handler(request: httpx.Request) -> httpx.Response:
        nested = "<b>a" * (service.MAX_PAGE_BYTES // 4)
        return httpx.Response(200, headers={"content-type": "text/html"}, text=nested)

    stored = await fetch_with(db, created["id"], handler)

    assert stored.fetch_state is FetchState.FAILED
    assert stored.fetch_error == "This page is too complex to read: only the link was kept"


async def test_the_page_is_read_off_the_event_loop(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await capture(world.editor.client, url="https://example.com/page")
    threads = []

    def recording(html: str) -> Readable:
        threads.append(threading.current_thread())
        return readable(html)

    monkeypatch.setattr(service, "readable", recording)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, text=page_html())

    stored = await fetch_with(db, created["id"], handler)

    assert stored.fetch_state is FetchState.DONE
    assert len(threads) == 1
    assert threads[0] is not threading.main_thread()


async def test_the_whole_fetch_has_a_deadline(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A site that keeps sending a byte now and then never trips the timeout of each read."""
    monkeypatch.setattr(service, "FETCH_DEADLINE", 0.2)
    created = await capture(world.editor.client, url="https://example.com/slow")

    async def trickle() -> AsyncIterator[bytes]:
        while True:
            yield b"<p>"
            await asyncio.sleep(0.01)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=trickle())

    stored = await asyncio.wait_for(fetch_with(db, created["id"], handler), timeout=30)

    assert stored.fetch_state is FetchState.FAILED
    assert stored.fetch_error == "The site took too long to answer"


async def test_pages_being_read_and_captures_per_hour_are_limited(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = world.editor.client
    monkeypatch.setattr(service, "MAX_PENDING_FETCHES", 2)
    first = await capture(editor, url="https://example.com/1")
    await capture(editor, url="https://example.com/2")

    held = await capture(editor, 429, url="https://example.com/3")

    assert (held["code"], held["params"]) == ("capture.too_many_pending", {"limit": 2})
    # Text needs no reading, and other people are not held back.
    await capture(editor, text="A thought")
    await capture(world.admin.client, url="https://example.com/1")
    # Asking to read a page again counts as well.
    await editor.delete(f"/capture/{first['id']}")
    third = await capture(editor, url="https://example.com/3", text="Selected")
    refetched = await editor.post(f"/capture/{third['id']}/fetch")
    assert refetched.status_code == 200
    again = await capture(editor, 429, url="https://example.com/4")
    assert again["code"] == "capture.too_many_pending"

    monkeypatch.setattr(service.hourly_limiter, "limit", 5)
    response = await editor.post("/capture", json={"text": "One more"})
    assert response.status_code == 429
    assert response.json()["code"] == "capture.rate_limited"
    assert int(response.headers["retry-after"]) > 0
    assert (await world.admin.client.post("/capture", json={"text": "Mine"})).status_code == 201


async def test_the_sweeper_leaves_running_and_exhausted_fetches_alone(
    db: AsyncSession, world: World
) -> None:
    created = await capture(world.editor.client, url="https://example.com/stuck")
    capture_id = uuid.UUID(created["id"])
    old = datetime.now(UTC) - service.STALE_FETCH - timedelta(minutes=1)
    await db.execute(update(Capture).values(fetch_requested_at=old))
    await db.execute(text("UPDATE procrastinate_jobs SET status = 'doing'"))
    await db.commit()

    # Its job is running: queueing it again would read the page twice at once.
    assert await service.stale_fetches(db) == []

    await db.execute(text("UPDATE procrastinate_jobs SET status = 'failed'"))
    await db.commit()
    assert await service.stale_fetches(db) == [capture_id]

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("the worker stopped while reading")

    # Each run counts; after the last attempt the capture fails for good.
    for _ in range(service.MAX_FETCH_ATTEMPTS):
        with pytest.raises(RuntimeError):
            await fetch_with(db, created["id"], unreachable)
        await db.rollback()
    stored = await fetch_with(db, created["id"], unreachable)
    assert stored.fetch_state is FetchState.FAILED
    assert stored.fetch_attempts == service.MAX_FETCH_ATTEMPTS
    assert "several attempts" in stored.fetch_error
    assert await service.stale_fetches(db) == []
    await capture_tasks.sweep_fetches.func()
    waiting = "SELECT count(*) FROM procrastinate_jobs WHERE status = 'todo'"
    assert await db.scalar(text(waiting)) == 0

    # Asking again starts over.
    retried = await world.editor.client.post(f"/capture/{created['id']}/fetch")
    assert retried.json()["fetch"]["state"] == "pending"
    assert (await db.get_one(Capture, capture_id, populate_existing=True)).fetch_attempts == 0


async def test_a_fetch_stuck_for_long_is_given_up(db: AsyncSession, world: World) -> None:
    created = await capture(world.editor.client, url="https://example.com/stalled")
    long_ago = datetime.now(UTC) - service.GIVE_UP_FETCH - timedelta(minutes=1)
    await db.execute(update(Capture).values(fetch_requested_at=long_ago))
    await db.execute(text("UPDATE procrastinate_jobs SET status = 'doing'"))
    await db.commit()

    await capture_tasks.sweep_fetches.func()

    stored = await db.get_one(Capture, uuid.UUID(created["id"]), populate_existing=True)
    assert stored.fetch_state is FetchState.FAILED
    assert "several attempts" in stored.fetch_error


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
