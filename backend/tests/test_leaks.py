"""Nobody is shown what they may not read: not a title, a name, an id or a count.

``leak_world`` builds a company where everything reserved to some people carries a word of
its own; these tests ask every readable route and tool, valid requests all of them, as
people with different access, and look for those words and ids in the answers.

The routes are walked in ``test_leaks_routes*`` and ``test_leaks_posts*``.

A new route or tool that reads has to be asked here (``leak_routes``), or set aside there
with a reason.
"""

import json
import re
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import realtime
from syna.auth.service import create_session
from syna.main import app
from syna.mcp.tools import TOOLS
from syna.notifications import email
from syna.notifications.models import Notification
from syna.realtime.models import RealtimeConnection

from . import leak_routes
from .ask_support import FakeChat
from .automation_support import run_due
from .conftest import SESSION_COOKIE, Api, Streams, World
from .leak_walk import (
    chat,
    company,
    fresh_limits,
    in_the_app,
    scene,
    told,
)
from .leak_world import LeakWorld, build, work_in_closed
from .mcp_support import call, connect
from .route_walk import api_routes
from .test_claude_code import api
from .test_notification_events import cursor_of
from .test_push import PushService, decrypt, device, run_push, service, subscribe  # noqa: F401

__all__ = ["api", "chat", "company", "scene"]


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


def _says_before(path: str, method: str) -> bool:
    """Whether a change can be asked for only to see what it does."""
    schemas = app.openapi()["components"]["schemas"]
    asked = app.openapi()["paths"][f"/api/v1{path}"][method.lower()].get("requestBody")
    if asked is None:
        return False
    body = next(iter(asked["content"].values()))["schema"].get("$ref", "").rpartition("/")[2]
    fields = schemas.get(body, {}).get("properties", {})
    return bool({"dry_run", "preview_token"} & fields.keys())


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
        await in_the_app(company)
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
