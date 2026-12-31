"""What the leak tests share: the company, and the walks over every route that is read.

The walks take minutes, so each has a file of its own: files are what the checks share out.
"""

import asyncio
import json
from collections import defaultdict

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits
from syna.ask import router as ask_router
from syna.config import get_settings
from syna.mcp.server import rate_limit
from syna.pages.router import link_previews
from syna.sharing.limits import public_limiter

from . import leak_routes
from .ask_support import FakeChat, install_models
from .automation_support import run_due
from .conftest import Api, World
from .connection_fakes import Scenario, install, item
from .leak_world import LeakWorld, build
from .route_walk import api_routes
from .search_support import install_embeddings

# People who reach part of the company, one of them from outside and by a group, and the
# owner, who reads no private page.
READERS = ("editor", "limited", "external", "owner")
# Those most routes refuse outright: after one refusal a route is not asked again.
STRANGERS = ("guest", "nobody", "bot", "leaver", "hooks of editor", "hooks of limited")

# The routes of what is shared from outside, about half of the walk.
SHARED = "/shared-pages/"


@pytest.fixture
def scene(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_dir", tmp_path / "blobs")
    monkeypatch.setattr(settings, "atlassian_import_work_dir", tmp_path / "atlassian")
    monkeypatch.setattr(settings, "atlassian_import_processes", 1)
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


async def in_the_app(company: LeakWorld) -> LeakWorld:
    """The same people, with the token of the Syna app in the place of the cookie."""
    for actor in company.people.values():
        actor.client = await company.api.app(actor)
    return company


def fresh_limits() -> None:
    for limiter in (public_limiter, link_previews, rate_limit, ask_router.throttle):
        limiter.clear()


def told(leaks: dict[tuple, set[str]]) -> str:
    return "\n".join(f"{sorted(who)} {where}: {what}" for (where, what), who in leaks.items())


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


async def walk_routes(company: LeakWorld, *, shared: bool) -> None:
    """Every route that is read, in two halves: what is shared from outside, and the rest."""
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
        if route.path.startswith(SHARED) is not shared:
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
    never = {path for path in walked - opened if path.startswith(SHARED) is shared}
    assert never == {p for p in leak_routes.NEVER_OPEN if p.startswith(SHARED) is shared}


async def walk_posts(company: LeakWorld, chat: FakeChat) -> None:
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
