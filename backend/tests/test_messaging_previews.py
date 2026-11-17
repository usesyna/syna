"""Link previews: fetched for external links only, from public addresses only, as plain text,
cached across the instance, and never for integrations unless the workspace allows it."""

import ipaddress
import uuid

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.messaging import previews
from syna.messaging.integration_models import LinkPreviewCache
from syna.messaging.models import Message
from syna.realtime.models import RealtimeEvent

from .bot_support import add_bot, bot_post, bot_token, install_bot
from .conftest import Api, World
from .database_support import create_database
from .messaging import create_channel, post
from .test_page_memory import create as create_page
from .test_whiteboards import create as create_board

PAGE = """<html><head>
<title>Fallback title</title>
<meta property="og:title" content="Quarterly &amp; plan">
<meta name="description" content="What we ship <b>next</b>\u0007 quarter">
<meta property="og:site_name" content="Example">
<meta property="og:image" content="https://example.com/tracker.png">
</head><body>ignored</body></html>"""


class Site:
    """A fake web: answers every address from ``pages``, and counts the requests."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.pages: dict[str, httpx.Response] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        response = self.pages.get(str(request.url))
        if response is None:
            return httpx.Response(200, text=PAGE, headers={"Content-Type": "text/html"})
        return response

    def streamed(self, request: httpx.Request) -> httpx.Response:
        """As a network answers: a body still to be read, as it was sent."""
        answer = self.handler(request)
        if not answer.is_stream_consumed:
            return answer
        return httpx.Response(
            answer.status_code, headers=answer.headers, stream=httpx.ByteStream(answer.content)
        )

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.streamed))


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    fake = Site()
    monkeypatch.setattr(previews, "client", fake.client)
    return fake


async def refresh(message: dict) -> dict:
    await previews.refresh(uuid.UUID(message["id"]))
    return message


async def shown(world: World, message: dict) -> list[dict]:
    response = await world.editor.client.get(f"/messages/{message['id']}")
    return response.json()["link_previews"]


async def test_an_external_link_gets_a_plain_text_preview(
    world: World, site: Site, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(world.editor, channel, "Read https://example.com/plan, then reply")
    assert message["link_previews"] == []
    await refresh(message)
    assert await shown(world, message) == [
        {
            "url": "https://example.com/plan",
            "title": "Quarterly & plan",
            "description": "What we ship next quarter",
            "site_name": "Example",
        }
    ]
    # No image is fetched or linked.
    assert site.requests == ["https://example.com/plan"]

    # The same address again comes from the cache, without who posted it.
    other = await post(world.editor, channel, "again https://example.com/plan")
    await refresh(other)
    assert len(site.requests) == 1
    cached = await db.scalar(select(LinkPreviewCache))
    assert cached.url == "https://example.com/plan"
    assert {column.name for column in LinkPreviewCache.__table__.columns}.isdisjoint(
        {"user_id", "message_id", "conversation_id", "workspace_id"}
    )


async def test_links_to_syna_are_references_and_never_fetched(world: World, site: Site) -> None:
    page_id = uuid.uuid4()
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(
        world.editor,
        channel,
        f"See http://localhost:5180/w/acme/p/general/pages/{page_id}?thread=1 please, "
        f"and http://localhost:5180/w/acme/c/{channel['id']}/t/{uuid.uuid4()}",
    )
    assert {"type": "page", "id": str(page_id)} in message["mentions"]
    assert {"type": "channel", "id": channel["id"]} in message["mentions"]
    await refresh(message)
    assert site.requests == []
    assert await shown(world, message) == []


async def test_links_to_pages_databases_and_whiteboards_resolve_for_each_reader(
    world: World, site: Site
) -> None:
    owner, base = world.owner, "http://localhost:5180/w/acme/p/general"
    page = await create_page(owner, world.general, "Handbook", level_rank=0)
    database = await create_database(owner, world.general, "Customers", level_rank=0)
    payroll = await create_database(owner, world.general, "Payroll", level_rank=30)
    board = await create_board(owner, world.general, "Sketch", level_rank=0)
    reorg = await create_board(owner, world.general, "Reorg", level_rank=30)
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(
        owner,
        channel,
        f"{base}/pages/{page['id']} {base}/pages/{database['id']} {base}/pages/{payroll['id']} "
        f"{base}/whiteboards/{board['id']} and http://localhost:5180/whiteboards/{reorg['id']}",
    )
    assert {"type": "whiteboard", "id": board["id"]} in message["mentions"]
    assert {"type": "whiteboard", "id": reorg["id"]} in message["mentions"]
    await refresh(message)
    assert site.requests == []

    response = await world.editor.client.get(f"/messages/{message['id']}/references")
    assert response.status_code == 200, response.text
    found = response.json()
    assert [(p["page_id"], p["state"], p["title"], p["kind"]) for p in found["pages"]] == [
        (page["id"], "available", "Handbook", "doc"),
        (database["id"], "available", "Customers", "database"),
        (payroll["id"], "restricted", None, None),
    ]
    assert [(b["whiteboard_id"], b["state"], b["title"]) for b in found["whiteboards"]] == [
        (board["id"], "available", "Sketch"),
        (reorg["id"], "restricted", None),
    ]
    assert "Payroll" not in response.text
    assert "Reorg" not in response.text

    whole = (await owner.client.get(f"/messages/{message['id']}/references")).json()
    assert [p["title"] for p in whole["pages"]] == ["Handbook", "Customers", "Payroll"]
    assert [b["title"] for b in whole["whiteboards"]] == ["Sketch", "Reorg"]


async def test_private_addresses_redirects_and_other_answers_give_no_preview(
    world: World, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.pages["https://example.com/moved"] = httpx.Response(
        302, headers={"Location": "https://127.0.0.1/admin"}
    )
    site.pages["https://example.com/plain"] = httpx.Response(
        302, headers={"Location": "http://example.com/plan"}
    )
    site.pages["https://example.com/file"] = httpx.Response(
        200, content=b"%PDF", headers={"Content-Type": "application/pdf"}
    )
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(
        world.editor,
        channel,
        "https://example.com/moved https://example.com/plain https://example.com/file",
    )
    await refresh(message)
    assert await shown(world, message) == []
    # The private address after the redirect was never requested.
    assert "https://127.0.0.1/admin" not in site.requests
    assert "http://example.com/plan" not in site.requests


async def test_an_address_resolving_to_a_private_network_is_not_fetched(
    world: World, monkeypatch: pytest.MonkeyPatch, db: AsyncSession
) -> None:
    async def private(host: str, port: int) -> list:
        return [ipaddress.ip_address("10.0.0.5")]

    monkeypatch.setattr(net, "_resolve", private)
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(world.editor, channel, "https://intranet.example.com/secrets")
    await refresh(message)
    assert await shown(world, message) == []
    cached = await db.scalar(select(LinkPreviewCache))
    assert cached.ok is False


async def test_at_most_three_previews_and_the_author_removes_one(world: World, site: Site) -> None:
    channel = await create_channel(world.editor, world.general, "links")
    links = " ".join(f"https://example.com/{n}" for n in range(5))
    message = await refresh(await post(world.editor, channel, links))
    assert [p["url"] for p in await shown(world, message)] == [
        f"https://example.com/{n}" for n in range(3)
    ]

    other = await world.admin.client.delete(
        f"/messages/{message['id']}/previews", params={"url": "https://example.com/0"}
    )
    assert other.status_code == 403
    removed = await world.editor.client.delete(
        f"/messages/{message['id']}/previews", params={"url": "https://example.com/0"}
    )
    assert removed.status_code == 204
    assert [p["url"] for p in await shown(world, message)] == [
        "https://example.com/1",
        "https://example.com/2",
    ]
    # An edit does not bring it back.
    await world.editor.client.patch(f"/messages/{message['id']}", json={"body": links + " edited"})
    await refresh(message)
    assert "https://example.com/0" not in [p["url"] for p in await shown(world, message)]


async def test_the_workspace_switches_previews_off_and_integrations_get_none_by_default(
    api: Api, world: World, site: Site, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "links")
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    await add_bot(world.editor, channel, bot)
    said = await refresh(await bot_post(client, channel, "https://example.com/bot"))
    assert await shown(world, said) == []
    assert site.requests == []

    allowed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"integration_link_previews": True}
    )
    assert allowed.status_code == 200, allowed.text
    said = await refresh(await bot_post(client, channel, "https://example.com/bot2"))
    assert len(await shown(world, said)) == 1

    await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"link_previews": False}
    )
    person = await refresh(await post(world.editor, channel, "https://example.com/person"))
    assert await shown(world, person) == []
    assert "https://example.com/person" not in site.requests


def test_previews_are_plain_text_cut_to_their_length() -> None:
    long_title = "A" * 500
    found = previews.read_preview(
        f"<head><meta property='og:title' content='{long_title}'>"
        "<meta property='og:description' content='&lt;script&gt;alert(1)&lt;/script&gt; ok'>"
    )
    assert len(found["title"]) == previews.TITLE_LENGTH
    assert found["description"] == "alert(1) ok"
    assert previews.read_preview("<head><title>‮evil\u0000</title>")["title"] == "evil"


async def test_posting_enqueues_the_previews_and_the_update_reaches_clients(
    world: World, site: Site, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(world.editor, channel, "https://example.com/live")
    queued = await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = :name"),
        {"name": previews.FETCH_TASK},
    )
    assert queued == {"message_id": message["id"]}
    await refresh(message)
    updated = await db.scalar(
        select(RealtimeEvent.payload)
        .where(RealtimeEvent.type == "message.updated")
        .order_by(RealtimeEvent.seq.desc())
        .limit(1)
    )
    assert updated["message"]["link_previews"][0]["title"] == "Quarterly & plan"


async def test_previews_go_with_the_text_they_came_from(
    world: World, site: Site, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(
        world.editor, channel, "https://example.com/old and https://example.com/kept"
    )
    await refresh(message)
    assert [p["url"] for p in await shown(world, message)] == [
        "https://example.com/old",
        "https://example.com/kept",
    ]
    edited = await world.editor.client.patch(
        f"/messages/{message['id']}", json={"body": "only https://example.com/kept now"}
    )
    assert [p["url"] for p in edited.json()["link_previews"]] == ["https://example.com/kept"]
    await world.editor.client.delete(f"/messages/{message['id']}")
    stored = await db.scalar(
        select(Message.link_previews).where(Message.id == uuid.UUID(message["id"]))
    )
    await db.commit()
    assert stored == []


async def test_a_page_in_an_odd_charset_or_compressed_gives_no_preview(
    world: World, site: Site, db: AsyncSession
) -> None:
    import gzip

    site.pages["https://example.com/hex"] = httpx.Response(
        200, content=PAGE.encode(), headers={"Content-Type": "text/html; charset=hex"}
    )
    site.pages["https://example.com/unknown"] = httpx.Response(
        200, content=PAGE.encode(), headers={"Content-Type": "text/html; charset=nope-42"}
    )
    # Ten megabytes that fit in a few kilobytes on the wire.
    bomb = gzip.compress(b"<html><head><title>" + b" " * (10 * 1024 * 1024))
    site.pages["https://example.com/bomb"] = httpx.Response(
        200,
        stream=httpx.ByteStream(bomb),
        headers={"Content-Type": "text/html", "Content-Encoding": "gzip"},
    )
    channel = await create_channel(world.editor, world.general, "links")
    message = await post(
        world.editor,
        channel,
        "https://example.com/hex https://example.com/unknown https://example.com/bomb",
    )
    await refresh(message)
    assert await shown(world, message) == []
    # Each is remembered as a page without a preview: not fetched again by a retry.
    failed = await db.scalars(select(LinkPreviewCache.url).where(~LinkPreviewCache.ok))
    assert set(failed) == {
        "https://example.com/hex",
        "https://example.com/unknown",
        "https://example.com/bomb",
    }


async def test_the_body_is_asked_uncompressed(
    world: World, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx.Request] = []
    handler = site.handler

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(site, "handler", recording)
    assert await previews.fetch("https://example.com/plan") is not None
    assert seen[0].headers["accept-encoding"] == "identity"


async def test_the_assistant_answers_get_no_preview(
    world: World, site: Site, db: AsyncSession
) -> None:
    from syna.messaging.models import AuthorKind

    channel = await create_channel(world.editor, world.general, "links")
    message = await post(world.editor, channel, "https://example.com/from-the-assistant")
    await db.execute(
        Message.__table__.update()
        .where(Message.id == uuid.UUID(message["id"]))
        .values(author_kind=AuthorKind.ASSISTANT.value)
    )
    await db.commit()
    await refresh(message)
    assert site.requests == []
