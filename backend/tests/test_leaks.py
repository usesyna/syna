"""Nobody is shown what they may not read: not a title, a name, an id or a count.

``leak_world`` builds a company where everything reserved to some people carries a word of
its own; these tests ask every readable route and tool, valid requests all of them, as
people with different access, and look for those words and ids in the answers.

A new route or tool that reads has to be asked here (``leak_routes``), or set aside there
with a reason.
"""

import asyncio
import json
import re
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits, realtime
from syna.ask import router as ask_router
from syna.auth.service import create_session
from syna.config import get_settings
from syna.main import app
from syna.mcp.server import rate_limit
from syna.mcp.tools import TOOLS
from syna.notifications import email
from syna.notifications.models import Notification
from syna.pages.router import link_previews
from syna.realtime.models import RealtimeConnection
from syna.sharing.limits import public_limiter

from . import leak_routes
from .ask_support import FakeChat, install_models
from .automation_support import run_due
from .conftest import SESSION_COOKIE, Api, Streams, World
from .connection_fakes import Scenario, install, item
from .leak_world import LeakWorld, build, work_in_closed
from .mcp_support import call, connect
from .route_walk import api_routes
from .search_support import install_embeddings
from .test_claude_code import api
from .test_notification_events import cursor_of
from .test_push import PushService, decrypt, device, run_push, service, subscribe  # noqa: F401

__all__ = ["api"]

# People who reach part of the company, one of them from outside and by a group, and the
# owner, who reads no private page.
READERS = ("editor", "limited", "external", "owner")
# Those most routes refuse outright: after one refusal a route is not asked again.
STRANGERS = ("guest", "nobody", "bot", "leaver", "hooks of editor", "hooks of limited")


@pytest.fixture
def scene(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_dir", tmp_path / "blobs")
    monkeypatch.setattr(settings, "synced_blocks_enabled", True)
    for limit in ("RULE_PER_HOUR", "CALLER_PER_HOUR", "WORKSPACE_PER_MINUTE"):
        monkeypatch.setattr(limits, f"AUTOMATION_PREVIEWS_PER_{limit}", 10_000)
    install_embeddings(monkeypatch)
    page = [item(1, title="Imported"), item(2, title="zqsecretitemzq", labels=("ops",))]
    install(monkeypatch, Scenario(pages=[page]))


@pytest.fixture
async def company(scene: None, api: Api, world: World, db: AsyncSession) -> LeakWorld:
    company = await build(api, world, db)
    # Every waiting job, so that the memory holds what was written, however long it takes.
    await run_due()
    return company


async def _in_the_app(company: LeakWorld) -> LeakWorld:
    """The same people, with the token of the Syna app in the place of the cookie."""
    for actor in company.people.values():
        actor.client = await company.api.app(actor)
    return company


@pytest.fixture(params=["browser", "app"])
async def signed_in(request: pytest.FixtureRequest, company: LeakWorld) -> LeakWorld:
    return await _in_the_app(company) if request.param == "app" else company


def fresh_limits() -> None:
    for limiter in (public_limiter, link_previews, rate_limit, ask_router.throttle):
        limiter.clear()


def told(leaks: dict[tuple, set[str]]) -> str:
    return "\n".join(f"{sorted(who)} {where}: {what}" for (where, what), who in leaks.items())


def test_every_route_and_tool_that_reads_is_asked_or_set_aside() -> None:
    routes = api_routes()
    gets = {route.path for route in routes if route.method == "GET"}
    posts = {route.path for route in routes if route.method == "POST"}
    asked = leak_routes.POSTS.keys()
    writes = set(leak_routes.WRITES.split())
    assert posts - asked - writes == set(), "read in POSTS, or listed in WRITES"
    assert (asked | writes) - posts == set()
    assert not asked & writes
    asks_first = {
        route.path
        for route in routes
        if route.method in ("PUT", "PATCH") and _says_before(route.path, route.method)
    }
    assert asks_first == leak_routes.PREVIEWS.keys()
    named = leak_routes.NOT_WALKED.keys() | leak_routes.NEVER_OPEN.keys()
    named |= leak_routes.PATHS.keys() | leak_routes.QUERIES.keys()
    assert named - gets == set()
    reading = {name for name, tool in TOOLS.items() if not tool.writes}
    assert reading == leak_routes.TOOLS.keys() | leak_routes.TOOLS_NOT_CALLED.keys()


async def test_no_route_shows_what_its_reader_may_not_read(signed_in: LeakWorld) -> None:
    company = signed_in
    leaks: dict[tuple, set[str]] = defaultdict(set)
    opened, broken = set(), set()

    async def ask(path: str, url: str, params: dict, reader: str) -> int:
        response = await company.readers[reader].get(url, params=params)
        status = response.status_code
        if response.is_success:
            opened.add(path)
        elif status in (422, 429) or status >= 500:
            broken.add((path, status, response.text[:200]))
        given = url + json.dumps(params)
        for name in company.hidden.seen(reader, leak_routes.text_of(response), given=given):
            leaks[path, name].add(reader)
        return status

    for route in api_routes():
        if route.method != "GET" or route.path in leak_routes.NOT_WALKED:
            continue
        strangers = set(STRANGERS)
        for values, params in leak_routes.requests(company, route.path):
            fresh_limits()
            url = route.url(values)
            who = [*READERS, *sorted(strangers)]
            answers = await asyncio.gather(*(ask(route.path, url, params, name) for name in who))
            refused = {
                name for name, status in zip(who, answers, strict=True) if status in (401, 403)
            }
            strangers -= refused
            if route.path not in opened:
                # Of the author alone: it is there to be found.
                await ask(route.path, url, params, "author")
    assert not leaks, told(leaks)
    assert not {found for found in broken if found[0] not in leak_routes.REFUSES}
    # A route that opened for nobody proved nothing.
    walked = {r.path for r in api_routes() if r.method == "GET"} - leak_routes.NOT_WALKED.keys()
    assert walked - opened == leak_routes.NEVER_OPEN.keys()


@pytest.fixture
def chat(company: LeakWorld, monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    """Models that answer with what they are given, so that it can be looked at."""
    fake = install_models(monkeypatch)
    answer = fake._text

    def text(body: dict) -> str:
        prompt = body["messages"][-1]["content"]
        if prompt.startswith('{"text": '):
            return json.loads(prompt)["text"]
        labels = "response_format" in body
        return '{"labels": ["x"]}' if labels else answer(body)

    monkeypatch.setattr(fake, "_text", text)
    return fake


def _says_before(path: str, method: str) -> bool:
    """Whether a change can be asked for only to see what it does."""
    schemas = app.openapi()["components"]["schemas"]
    asked = app.openapi()["paths"][f"/api/v1{path}"][method.lower()].get("requestBody")
    if asked is None:
        return False
    body = next(iter(asked["content"].values()))["schema"].get("$ref", "").rpartition("/")[2]
    fields = schemas.get(body, {}).get("properties", {})
    return bool({"dry_run", "preview_token"} & fields.keys())


async def test_no_post_that_reads_shows_what_its_reader_may_not_read(
    signed_in: LeakWorld, chat: FakeChat
) -> None:
    company = signed_in
    leaks: dict[tuple, set[str]] = defaultdict(set)
    opened, broken = set(), set()
    names = company.names | {"me": str(company.editor.id)}
    for route in api_routes():
        asked = leak_routes.POSTS if route.method == "POST" else leak_routes.PREVIEWS
        bodies = asked.get(route.path, []) if route.method in ("POST", "PUT", "PATCH") else []
        for values in leak_routes.paths(company, route.path) if bodies else []:
            for body in [entry for one in bodies for entry in leak_routes.spread(names, one)]:
                for reader in READERS:
                    fresh_limits()
                    chat.requests.clear()
                    url = route.url(values)
                    response = await company.readers[reader].request(route.method, url, json=body)
                    if response.is_success:
                        opened.add(route.path)
                    elif response.status_code in (422, 429) or response.status_code >= 500:
                        broken.add((route.path, response.status_code, response.text[:200]))
                    # What the model was given counts too.
                    text = leak_routes.text_of(response) + json.dumps(chat.requests)
                    for name in company.hidden.seen(reader, text, given=url + json.dumps(body)):
                        leaks[route.path, name].add(reader)
    assert not leaks, told(leaks)
    assert not {found for found in broken if found[0] not in leak_routes.REFUSES}
    assert (leak_routes.POSTS | leak_routes.PREVIEWS).keys() - opened == set()


async def test_no_tool_shows_what_its_reader_may_not_read(
    company: LeakWorld, chat: FakeChat
) -> None:
    leaks: dict[tuple, set[str]] = defaultdict(set)
    opened = set()
    for person in ("editor", "external", "owner"):
        _, made = await company.api.token(
            company.people[person], name="tools", include_conversations=True
        )
        async with connect(made["token"]) as client:
            for tool, choices in leak_routes.TOOLS.items():
                for arguments in [a for c in choices for a in leak_routes.spread(company.names, c)]:
                    fresh_limits()
                    chat.requests.clear()
                    result = await call(client, tool, **arguments)
                    if not result.is_error:
                        opened.add(tool)
                    text = result.dump() + json.dumps(chat.requests)
                    given = json.dumps(arguments)
                    for name in company.hidden.seen(person, text, given=given):
                        leaks[tool, name].add(person)
    assert not leaks, told(leaks)
    assert leak_routes.TOOLS.keys() - opened == set()


@pytest.mark.parametrize("app", [False, True])
async def test_work_in_what_is_reserved_is_not_noticed_by_others(
    app: bool,
    scene: None,
    api: Api,
    world: World,
    db: AsyncSession,
    streams: Streams,
    service: PushService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not in live events, missed events, mails, pushes, counts or the order of anything."""
    people = ("editor", "limited", "external")
    cursors = {}

    async def before_closing(company: LeakWorld) -> None:
        for name in people:
            cursors[name] = await cursor_of(streams, company.people[name], db)

    company = await build(api, world, db, before_closing)
    if app:
        await _in_the_app(company)
    leaks: dict[tuple, set[str]] = defaultdict(set)

    def look(where: str, name: str, text: str) -> None:
        for found in company.hidden.seen(name, text):
            leaks[where, found].add(name)

    # Nothing is read until the end: with a full queue a client would not see the pings either.
    unread = {"max_queue": None}
    missed = {
        n: await streams.connect(company.people[n], cursor=cursors[n], **unread) for n in people
    }
    live = {n: await streams.connect(company.people[n], **unread) for n in (*people, "guest")}
    author = await streams.connect(company.author, **unread)
    # Every waiting job, so that nothing depends on how long the test takes.
    await run_due()
    before = await _counted(company, people)
    await work_in_closed(company)
    await run_due()
    after = await _counted(company, people)
    changed = {key: (before[key], after[key]) for key in before if after[key] != before[key]}
    assert not changed, changed

    everyone = [actor.id for actor in company.people.values()]
    await realtime.publish(db, "test.end", {}, realtime.to_users(everyone))
    await db.commit()
    for where, open_streams in (("missed event", missed), ("event", live)):
        for name, stream in open_streams.items():
            for frame in await stream.until("test.end"):
                look(f"{where} {frame['type']}", name, json.dumps(frame))
    seen_by_author = {frame["type"] for frame in await author.until("test.end")}
    assert {"database_row.updated", "comment_thread.created", "message.created"} <= seen_by_author
    for stream in streams.open:
        await stream.close()

    # Everyone was mentioned in the page and in the row while they were open.
    sent = await _mails(company, db, monkeypatch)
    for name, mails in sent.items():
        look("mail", name, " ".join(map(repr, mails)))
    assert sent["owner"]
    assert not sent["editor"]
    pushed = await _pushes(company, db, service)
    for name, messages in pushed.items():
        look("push", name, " ".join(messages))
    assert pushed["owner"]
    assert not leaks, told(leaks)


async def _counted(company: LeakWorld, people: tuple[str, ...]) -> dict[tuple, str]:
    """What the routes that count, list or order content answer."""
    found = {}
    for path in leak_routes.COUNTED:
        for values, params in leak_routes.requests(company, path):
            url = path.format(**values)
            for name in people:
                response = await company.readers[name].get(url, params=params)
                assert response.status_code != 422, response.text
                answer = re.sub(r'"refresh_after_ms": ?\d+', "", response.text)
                found[url, json.dumps(params), name] = answer
    return found


async def _mails(
    company: LeakWorld, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> dict[str, list]:
    outbox: list = []

    async def send(message: object) -> None:
        outbox.append(message)

    monkeypatch.setattr(email.mail, "configured", lambda: True)
    monkeypatch.setattr(email.mail, "deliverable", lambda _: True)
    monkeypatch.setattr(email.mail, "send", send)
    yesterday = datetime.now(UTC) - timedelta(days=1)
    await db.execute(update(Notification).values(created_at=yesterday, emailed_at=None))
    await db.commit()
    sent = {}
    for name, actor in company.people.items():
        outbox.clear()
        about = select(Notification.source_type, Notification.source_id).distinct()
        sources = await db.execute(about.where(Notification.user_id == actor.id))
        for source in sources.all():
            await email._send(db, actor.id, *source)
            await db.commit()
        sent[name] = list(outbox)
    return sent


async def _pushes(company: LeakWorld, db: AsyncSession, sent: PushService) -> dict[str, list[str]]:
    """What the browser of each person is sent of all that they were ever told of."""
    await db.execute(update(Notification).values(read_at=None))
    # Nobody is looking: who is gets no push.
    await db.execute(delete(RealtimeConnection))
    await db.commit()
    found = {}
    for name in ("editor", "limited", "external", "viewer", "author", "owner"):
        browser = company.api.client()
        browser.cookies.set(SESSION_COOKIE, await create_session(db, company.people[name].id))
        await db.commit()
        actor = replace(company.people[name], client=browser)
        subscription, key = device()
        await subscribe(actor, subscription)
        sent.requests.clear()
        await run_push(db, actor)
        auth = subscription["keys"]["auth"]
        found[name] = [decrypt(r.content, key, auth).decode() for r in sent.requests]
    return found
