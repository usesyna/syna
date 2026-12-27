"""An id somebody may not see is answered as one that does not exist.

Each request of ``hidden_ids`` is right: it is made once with an id nobody has, then with
the ids of what is hidden from who asks. The answers have to be the same, and so what is
written, down to the number of rows of each table.
"""

import json
import re
import uuid
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from typing import NamedTuple

import pytest

from syna.main import app
from syna.ratelimit import RateLimiter

from .hidden_ids import (
    ASKS,
    HIDDEN,
    KIND_OF,
    KINDS,
    PATH,
    READERS,
    SENT,
    Ask,
    add_more,
    add_work,
)
from .leak_world import LeakWorld
from .rolled_back import Undone, undone
from .route_walk import Route, api_routes
from .test_leaks import api, chat, company, scene  # noqa: F401

IS_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DIGEST = re.compile(r"\b[0-9a-f]{64}\b")
NAMED = re.compile(r"@([a-z_]+)$")
MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[^\"\s]*")


class Answer(NamedTuple):
    status: int
    code: str | None
    text: str
    written: tuple


def readers_of(world: LeakWorld, name: str) -> set[str]:
    readers = READERS.get(name)
    if readers is None:
        assert name in world.at, f"{name} is nothing of this company"
        found = world.hidden.ids.get(world.at[name].lower())
        assert found, f"say in READERS who reads {name}"
        readers = found[1]
    return readers


def closed_to(world: LeakWorld, by: str, kind: str) -> list[str]:
    """What of this kind ``by`` does not read."""
    return [name for name in KINDS[kind][1].split() if by not in readers_of(world, name)]


def refs(value: object, at: tuple = ()) -> Iterator[tuple[tuple, str]]:
    """Where the ids are, and their names; the key of a dictionary is ``(..., KEY)``."""
    if isinstance(value, str) and (named := NAMED.search(value)):
        yield at, named[1]
    elif isinstance(value, dict):
        for key, entry in value.items():
            if key.startswith("@"):
                yield (*at, KEY, key), key[1:]
            yield from refs(entry, (*at, key))
    elif isinstance(value, list):
        for index, entry in enumerate(value):
            yield from refs(entry, (*at, index))


KEY = object()


def swapped(body: object, at: tuple, value: str) -> object:
    """The body with ``value``, an id, in one place."""
    body = deepcopy(body)
    place = body
    path = at[:-2] if len(at) > 1 and at[-2] is KEY else at[:-1]
    for step in path:
        place = place[step]
    if path != at[:-1]:
        place[value] = place.pop(at[-1])
    else:
        place[at[-1]] = place[at[-1]].partition("@")[0] + value
    return body


def filled(body: object, names: dict[str, str]) -> object:
    """The body with every name in it replaced by what it stands for."""
    if isinstance(body, str):
        if body.startswith("$"):
            return names[body[1:]]
        before, found, name = body.partition("@")
        return before + names[name] if found and name in names else body
    if isinstance(body, dict):
        return {filled(key, names): filled(entry, names) for key, entry in body.items()}
    if isinstance(body, list):
        return [filled(entry, names) for entry in body]
    return body


async def answer(
    world: LeakWorld, undo: Undone, route: Route, ask: Ask, body: object, given: str = ""
) -> Answer:
    names = world.names | {"me": str(world.people[ask.by].id), "fresh": str(uuid.uuid4())}
    chosen = PATH | dict(pair.split("=") for pair in ask.path.split())
    async with undo.step():
        if ask.first is not None:
            names |= await ask.first(world, ask.by)
        values = {key: names.get(name, name) for key, name in chosen.items()}
        options = {ask.how: filled(body, names)}
        if ask.how == "data":
            options["files"] = {"file": ask.content}
        before = await undo.written()
        url = route.url(values)
        response = await world.readers[ask.by].request(route.method, url, **options)
        written = await undo.written() - before
    text = response.text
    if given:
        text = text.replace(given, "<asked>")
    asked = url + json.dumps(options.get(ask.how), default=str)
    text = IS_ID.sub(lambda found: found[0] if found[0] in asked else "<id>", text)
    text = DIGEST.sub("<digest>", MOMENT.sub("<moment>", text))
    code = None
    if response.status_code >= 400:
        code = response.json()["code"]
    return Answer(response.status_code, code, text, tuple(sorted(written.items())))


def shown(at: tuple) -> str:
    return ".".join("*" if step is KEY else str(step) for step in at)


async def differences(world: LeakWorld, undo: Undone, key: str, ask: Ask) -> list[str]:
    """What tells a hidden id from one that does not exist, in one request."""
    method, path = key.split(" ")
    route = Route(method, path, lambda: None)
    found = []
    right = await answer(world, undo, route, ask, ask.body)
    if right.status >= 400 and right.status != ask.refused:
        found.append(f"{key} by {ask.by} is not right: {right.status} {right.text[:300]}")
    for at, name in refs(ask.body):
        kind = KIND_OF.get(name)
        if kind is None:
            found.append(f"{key} {shown(at)}: say in KINDS what {name} is")
            continue
        nobody = "zzzzzzzz" if kind == "property" else str(uuid.uuid4())
        expected = await answer(world, undo, route, ask, swapped(ask.body, at, nobody), nobody)
        differs: dict[Answer, list[str]] = {}
        closed = closed_to(world, ask.by, kind)
        for hidden in dict.fromkeys([closed[0], closed[-1]]) if ask.few else closed:
            if hidden in ask.told.split():
                continue
            value = world.at[hidden]
            given = await answer(world, undo, route, ask, swapped(ask.body, at, value), value)
            if given != expected:
                differs.setdefault(given, []).append(hidden)
        found += [
            f"{key} {shown(at)}={' '.join(names)} by {ask.by}:\n"
            f"    {_told(given, expected)}\n    unknown: {_told(expected, given)}"
            for given, names in differs.items()
        ]
    return found


async def told_apart(
    world: LeakWorld, undo: Undone, route: Route, name: str, ask: Ask, hidden: list[str]
) -> list[str]:
    """What tells a hidden id in the address from one that does not exist."""

    async def with_id(value: str) -> Answer:
        path = [pair for pair in ask.path.split() if not pair.startswith(f"{name}=")]
        asked = replace(ask, path=" ".join([*path, f"{name}={value}"]))
        return await answer(world, undo, route, asked, asked.body, value)

    if not hidden:
        return []
    where = f"{route.method} {route.path} {name}"
    expected = await with_id(str(uuid.uuid4()))
    if expected.code == "request.invalid":
        return [f"{where} is not right, say in SENT what it needs: {expected.text[:200]}"]
    found = []
    for entry in hidden:
        given = await with_id(world.at[entry])
        if given != expected:
            found.append(
                f"{where}={entry} by {ask.by}:\n"
                f"    {_told(given, expected)}\n    unknown: {_told(expected, given)}"
            )
    return found


def _told(one: Answer, other: Answer) -> str:
    """What this answer says that the other does not."""
    pairs = enumerate(zip(one.text, other.text, strict=False))
    same = next((at for at, (mine, its) in pairs if mine != its), 0)
    parts = [f"{one.status} {one.code}"]
    if one.text != other.text:
        parts.append(one.text[max(0, same - 60) : same + 160])
    if one.written != other.written:
        parts.append(str([entry for entry in one.written if entry not in other.written]))
    return " ".join(parts)


# --- Everything that names something is asked --------------------------------

# Fields that look like ids and tell nothing of what is hidden, by the end of their name.
NO_ID = {
    "url redirect_url base_url path": "an address, or the name of a file of a skill",
    "token setup_token refresh_token undo_token preview_token": "sealed for who was given it",
    "client_id external_id credential_id": "an id of another service",
    "block_id after_block_id anchor_id replace_ids[] container_id": "a block of the page of the "
    "address",
    "option_ids[] button_id buttons[].id items[].id conversation_sections[].id undo_id": "a part "
    "of what the address names",
    "attempt_id upload_batch_id session_id installation_id": "chosen by who sends, and looked "
    "for among what they sent",
}
ASIDE = {
    "POST /ask/stream *": "the request of POST /ask, which is asked",
    "POST /pages/{page_id}/living-blocks trigger.property": "a trigger of databases, refused",
    **dict.fromkeys(
        (
            "PATCH /automation-rules/{rule_id} action.project_ids",
            "POST /workspaces/{workspace_id}/automation-rules action.project_ids",
            "POST /workspaces/{workspace_id}/automation-rules/dry-run action.project_ids",
            "POST /workspaces/{workspace_id}/automation-rules/matches action.project_ids",
        ),
        "of a living block, refused here: asked in POST /pages/{page_id}/living-blocks",
    ),
    "POST /mcp/claude-code/hooks/skills/usage *": "for the token of an installation: a skill that "
    "is not read is passed over like one that does not exist",
    "POST /unrouted-items/{unrouted_id}/file project_id": "of what a routing rule left waiting: "
    "the project is looked for as in the routing rules",
    "POST /notifications/push/subscriptions replaces": "looked for among one's own devices",
    "POST /linked-servers/{server_id}/notifications/read notification_id": "of another server",
    "POST /oauth/requests/{request_id}/approve workspace_id": "chosen in the middle of a sign-in, "
    "and looked for as in POST /auth/tokens",
    "DELETE /workspaces/{workspace_id}/favourites/{kind}/{target_id} expected_favourite_id": "of "
    "one's own list",
    "PUT /workspaces/{workspace_id}/favourites/order expected_items": "of one's own list",
    "PATCH /workspaces/{workspace_id}/settings kept": "read only",
    "POST /workspaces/{workspace_id}/settings/preview kept": "read only",
    **dict.fromkeys(
        (
            "POST /workspaces/{workspace_id}/connections config",
            "POST /instance/connections config",
            "PATCH /connections/{connection_id} config",
            "POST /connections/{connection_id}/actions/{action} input",
        ),
        "what the other service asks for",
    ),
    **dict.fromkeys(
        (
            "PUT /instance/agent-guide content",
            "POST /instance/agent-guide/preview content",
            "PUT /projects/{project_id}/agent-guide content",
            "PUT /me/drafts content",
        ),
        "a text: what it names is looked for by who reads it",
    ),
}
LOOKS_LIKE_AN_ID = re.compile(r"(^|_|\.)(ids?|property|by|token|path|url|parent|target)(\[\])?$")


def fields_of(schema: dict, parts: dict, at: str = "", seen: tuple = ()) -> Iterator[str]:
    """Where a body can name something, like ``items[].project_id``; ``{}`` for any key."""
    if "$ref" in schema:
        name = schema["$ref"].rpartition("/")[2]
        if name not in seen:
            yield from fields_of(parts[name], parts, at, (*seen, name))
        return
    for option in ("anyOf", "oneOf", "allOf"):
        for part in schema.get(option, ()):
            yield from fields_of(part, parts, at, seen)
    if schema.get("format") == "uuid" or (
        schema.get("type") == "string" and "enum" not in schema and LOOKS_LIKE_AN_ID.search(at)
    ):
        yield at
    if "items" in schema:
        yield from fields_of(schema["items"], parts, f"{at}[]", seen)
    for name, part in schema.get("properties", {}).items():
        yield from fields_of(part, parts, f"{at}.{name}" if at else name, seen)
    match schema.get("additionalProperties"):
        case True:
            yield f"{at}{{}}"
        case dict(part):
            yield from fields_of(part, parts, f"{at}{{}}", seen)


def named_in_writes() -> set[tuple[str, str]]:
    """Every field of every route that writes in which an id can be given."""
    described = app.openapi()
    parts = described["components"]["schemas"]
    found = set()
    for path, methods in described["paths"].items():
        for method, operation in methods.items():
            if method == "get":
                continue
            key = f"{method.upper()} {path.removeprefix('/api/v1')}"
            for content in operation.get("requestBody", {}).get("content", {}).values():
                found |= {(key, field) for field in fields_of(content["schema"], parts)}
            for asked in operation.get("parameters", ()):
                if asked["in"] == "query":
                    fields = fields_of(asked["schema"], parts, asked["name"])
                    found |= {(key, field) for field in fields}
    return found


def asked_in(body: object) -> Iterator[str]:
    for at, _ in refs(body):
        yield "".join(
            "{}" if step is KEY else "[]" if isinstance(step, int) else f".{step}" for step in at
        ).removeprefix(".")


def test_every_id_a_write_is_given_is_asked_or_set_aside() -> None:
    fields = named_in_writes()
    asked = {
        (key, field) for key, asks in ASKS.items() for ask in asks for field in asked_in(ask.body)
    }
    harmless = [name for names in NO_ID for name in names.split()]
    used = set()

    def covered(key: str, field: str) -> bool:
        free = field.partition("{}")
        for route, given in asked:
            if route == key and (given == field or (free[1] and given.startswith(free[0]))):
                return True
        for name in (f"{key} *", *(f"{key} {field[:end]}" for end in range(1, len(field) + 1))):
            if name in ASIDE:
                used.add(name)
                return True
        return any(field == name or field.endswith(f".{name}") for name in harmless)

    missing = {f"{key} {field}" for key, field in fields if not covered(key, field)}
    assert missing == set(), "ask them in hidden_ids.ASKS, or say in ASIDE why not"
    assert ASIDE.keys() - used == set()
    # What is asked is of a route that is there.
    routes = {f"{route.method} {route.path}" for route in api_routes()}
    assert ASKS.keys() - routes == set()


# Parameters of an address that name nothing somebody else may keep for themselves.
OPEN_PARAMETERS = {
    "action connection_action decision emoji index kind slot": "a word or a number",
    "token grant link hook_id": "a secret, not an id",
    "session_id token_id passkey_id binding_id subscription_id notification_id capture_id "
    "scheduled_id snippet_id proposal_id change_id publication_id report_id server_id run_id "
    "link_id entry_id turn_id": "one's own, or inside what the address names",
    "provider_id feedback_id job_id level_id invite_id bot_id emoji_id gif_id export_id "
    "review_id agent_id": "what the settings of the workspace or of the instance show",
}


def in_the_address(world: LeakWorld | None = None) -> Iterator[tuple[Route, str, Ask, list[str]]]:
    """Every parameter of every route that writes, a request for it, and what is hidden there."""
    for route in api_routes():
        key = f"{route.method} {route.path}"
        if route.method == "GET" or route.path.startswith(("/public/", "/oauth/")):
            continue
        ask = SENT.get(key) or ASKS.get(key, [Ask({})])[0]
        standing = PATH | dict(pair.split("=") for pair in ask.path.split())
        for name in re.findall(r"\{(\w+)\}", route.path):
            hidden = HIDDEN.get(name, "").split()
            if kind := KIND_OF.get(standing.get(name, "")):
                hidden += KINDS[kind][1].split()
            if world is not None:
                hidden = [entry for entry in hidden if ask.by not in readers_of(world, entry)]
            yield route, name, ask, list(dict.fromkeys(hidden))


def test_every_id_in_the_address_of_a_write_is_asked_or_set_aside() -> None:
    aside = {name for names in OPEN_PARAMETERS for name in names.split()}
    missing = {name for _, name, _, hidden in in_the_address() if not hidden} - aside
    assert missing == set(), "say in hidden_ids.HIDDEN what is hidden there"


# In parts, so that none takes minutes.
@pytest.mark.parametrize("part", ["bodies", "other bodies", "addresses"])
async def test_a_hidden_id_is_answered_like_one_that_does_not_exist(
    part: str,
    company: LeakWorld,  # noqa: F811
    chat: object,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(RateLimiter, "hit", lambda *_: None)
    await add_more(company)
    await add_work(company)
    found = []
    async with undone() as undo:
        if part == "addresses":
            for route, name, ask, hidden in in_the_address(company):
                found += await told_apart(company, undo, route, name, ask, hidden)
        else:
            for key, asks in list(ASKS.items())[part == "bodies" :: 2]:
                for ask in asks:
                    found += await differences(company, undo, key, ask)
    assert not found, "\n".join(found)
