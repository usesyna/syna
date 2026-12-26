"""Linking a second Syna server, a real one in another process, and working on it from here."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
import pytest
from sqlalchemy import func, select, text, update

from syna import crypto
from syna.config import get_settings
from syna.db import SessionLocal
from syna.linked import router as linked_router
from syna.linked import service
from syna.linked.models import LinkedServer, LinkedServerAttempt, LinkedServerRevocation
from syna.linked.tasks import retry_linked_revocations

from .conftest import PASSWORD, SETUP_TOKEN, TEST_DATABASE_URL, Api, World
from .linked_support import (
    OtherServer,
    _dsn,
    allow_linking,
    approve,
    come_back,
    command,
    link,
    run_other_server,
    start,
)


@pytest.fixture(scope="module")
def other_server() -> Iterator[OtherServer]:
    yield from run_other_server()


@dataclass
class There:
    """The other server with something on it."""

    server: OtherServer
    workspace: str
    project: str
    page: str
    private_page: str
    file: str
    database: str
    row: str
    status_property: dict

    @property
    def origin(self) -> str:
        return self.server.origin


def _ok(response: httpx.Response) -> dict:
    assert response.is_success, response.text
    return response.json()


@pytest.fixture(scope="module")
async def _there(other_server: OtherServer) -> AsyncIterator[There]:
    admin = other_server.admin = other_server.client()
    _ok(
        await admin.post(
            "/auth/setup",
            json={
                "setup_token": SETUP_TOKEN,
                "email": "admin@other.example",
                "name": "Ada Admin",
                "password": PASSWORD,
            },
        )
    )
    workspace = _ok(await admin.post("/workspaces", json={"name": "Community"}))["id"]
    projects = _ok(await admin.get(f"/workspaces/{workspace}/projects"))
    project = next(item["id"] for item in projects if item["is_default"])
    page = _ok(await admin.post(f"/projects/{project}/pages", json={"title": "Gardens"}))["id"]
    private = _ok(
        await admin.post(f"/projects/{project}/pages", json={"title": "Secret", "private": True})
    )["id"]
    _ok(await admin.put(f"/pages/{page}/content", json={"base_version": 0, "text": "Tomatoes"}))
    uploaded = _ok(
        await admin.post(
            f"/projects/{project}/attachments",
            files={"file": ("évil <b>.html", b"<script>alert(1)</script>", "text/html")},
        )
    )["id"]
    database = _ok(await admin.post(f"/projects/{project}/databases", json={"title": "Plots"}))[
        "id"
    ]
    status = _ok(
        await admin.post(
            f"/databases/{database}/properties", json={"name": "State", "type": "status"}
        )
    )
    row = _ok(await admin.post(f"/databases/{database}/rows", json={"title": "Plot 1"}))["id"]
    yield There(other_server, workspace, project, page, private, uploaded, database, row, status)
    await admin.aclose()


@pytest.fixture
async def there(_there: There) -> There:
    linked_router.requests.clear()
    linked_router.starts.clear()
    # Registrations are counted by address there, and every test comes from the same one.
    await _there.server.accept_links(True)
    return _there


@pytest.fixture
async def home(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    await allow_linking(monkeypatch, world.owner)
    return world


async def stored(server_id: str) -> LinkedServer | None:
    async with SessionLocal() as session:
        return await session.get(LinkedServer, uuid.UUID(server_id))


async def count(model: type) -> int:
    async with SessionLocal() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


# --- Linking ------------------------------------------------------------------


async def test_a_person_links_a_server_and_works_on_it(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    editor = home.editor.client
    url = await start(home.editor, f"{there.origin}/w/community?x=1")
    asked = parse_qs(urlsplit(url).query)
    assert url.startswith(f"{there.origin}/api/v1/oauth/authorize?")
    assert asked["scope"] == ["linked"]
    assert asked["code_challenge_method"] == ["S256"]
    server_id = (await come_back(home.editor, await approve(ada, url)))["linked"]

    [server] = _ok(await editor.get("/linked-servers"))
    assert server["origin"] == there.origin
    assert server["account_name"] == "Ann"
    assert server["state"] == "linked"
    assert not server["read_only"]
    assert "token" not in str(server)

    base = f"/linked-servers/{server_id}"
    names = {item["name"] for item in _ok(await editor.get(f"{base}/workspaces"))}
    assert "Community" in names
    inside = _ok(await editor.get(f"{base}/workspaces/{there.workspace}"))
    assert [item["id"] for item in inside["projects"]] == [there.project]
    assert inside["levels"]
    pages = _ok(await editor.get(f"{base}/projects/{there.project}/pages"))
    assert {item["title"] for item in pages} == {"Gardens", "Plots"}
    page = _ok(await editor.get(f"{base}/pages/{there.page}"))
    assert page["title"] == "Gardens"
    assert "Tomatoes" in str(page["content"])
    found = _ok(await editor.get(f"{base}/search", params={"q": "Gardens"}))
    assert isinstance(found["hits"], list)
    assert _ok(await editor.get(f"{base}/notifications/count")) == {"total": 0}
    assert _ok(await editor.get(f"{base}/notifications"))["items"] == []
    assert (await editor.post(f"{base}/notifications/read", json={})).status_code == 204
    assert _ok(await editor.post(f"{base}/check"))["state"] == "linked"

    renamed = _ok(await editor.patch(base, json={"name": "  Garden  club ", "icon": "🌱"}))
    assert (renamed["name"], renamed["icon"]) == ("Garden club", "🌱")


async def test_the_values_of_a_row_are_changed_there(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    base = f"/linked-servers/{await link(home.editor, ada, there.origin)}"
    editor = home.editor.client
    database = _ok(await editor.get(f"{base}/databases/{there.database}"))
    assert database["can_edit"]
    state = next(p for p in database["properties"] if p["id"] == there.status_property["id"])
    assert state["editable"]
    assert len(state["options"]) == 3
    [row] = _ok(await editor.get(f"{base}/databases/{there.database}/rows"))["rows"]
    change = {
        "base_version": row["version"],
        "title": "Plot one",
        "values": {state["id"]: state["options"][2]["id"]},
    }
    changed = _ok(await editor.patch(f"{base}/rows/{there.row}", json=change))
    assert changed["title"] == "Plot one"
    assert changed["cells"][state["id"]]["text"] == state["options"][2]["id"]
    # There it is the person's own change, made through this server: no agent wrote it.
    admin = there.server.admin
    assert admin is not None
    [token] = _ok(await ada.get("/auth/tokens"))
    written = _ok(await admin.get(f"/database-rows/{there.row}"))
    assert written["updated_by_agent"] == {"agent": "link", "client_name": token["name"]}
    [(kept,)] = there.server.sql("SELECT updated_by_agent FROM pages WHERE id = %s", there.row)
    assert kept["token_id"] == token["id"]
    assert there.server.sql(
        "SELECT DISTINCT updated_by_is_agent FROM memory_items WHERE updated_by_user_id = %s",
        kept["user_id"],
    ) in ([], [(False,)])
    # The same change again: the row is newer than what was read.
    again = await editor.patch(f"{base}/rows/{there.row}", json=change)
    assert again.status_code == 409
    assert again.json()["code"] == "linked.refused"


async def test_a_link_for_reading_changes_nothing(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin, read_only=True)
    editor = home.editor.client
    base = f"/linked-servers/{server_id}"
    assert not _ok(await editor.get(f"{base}/databases/{there.database}"))["can_edit"]
    change = {"base_version": 1, "title": "No"}
    refused = await editor.patch(f"{base}/rows/{there.row}", json=change)
    assert refused.json()["code"] == "linked.read_only"
    # The other server holds to it too, whatever this one asks.
    async with SessionLocal() as session:
        token = await service.access_token(
            await service.open_link(session, home.editor.id, uuid.UUID(server_id))
        )
    async with there.server.client(headers={"Authorization": f"Bearer {token}"}) as direct:
        written = await direct.patch(f"/database-rows/{there.row}", json=change)
    assert written.status_code == 403


async def test_a_file_comes_as_a_download_without_its_type(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin)
    file = await home.editor.client.get(f"/linked-servers/{server_id}/files/{there.file}")
    assert file.content == b"<script>alert(1)</script>"
    assert file.headers["content-type"] == "application/octet-stream"
    assert file.headers["content-disposition"].startswith("attachment;")
    assert file.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert file.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in file.headers["cache-control"]


# --- Whose link it is ---------------------------------------------------------


async def test_nobody_uses_the_link_of_another(home: World, there: There, api: Api) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin)
    base = f"/linked-servers/{server_id}"
    routes = [
        ("GET", "/workspaces"),
        ("GET", f"/pages/{there.page}"),
        ("GET", f"/files/{there.file}"),
        ("PATCH", f"/rows/{there.row}"),
        ("POST", "/check"),
        ("PATCH", ""),
        ("DELETE", ""),
    ]
    for method, path in routes:
        body = {"base_version": 1} if "/rows/" in path else {} if method == "PATCH" else None
        # The instance admin included.
        for other in (home.owner, home.viewer):
            refused = await other.client.request(method, base + path, json=body)
            assert refused.status_code == 404, (method, path)
            assert refused.json()["code"] == "linked.not_found"
        signed_out = await api.client().request(method, base + path, json=body)
        assert signed_out.status_code == 401
    assert _ok(await home.owner.client.get("/linked-servers")) == []
    # Nor does a token of the person themselves: only their browser session.
    client, _ = await api.token(home.editor, name="agent")
    assert (await client.get(f"{base}/workspaces")).status_code == 403
    assert (await client.get("/linked-servers")).status_code == 403


async def test_two_people_of_one_server_keep_their_own_access(home: World, there: There) -> None:
    ann = await there.server.person("Ann", there.workspace)
    admin = there.server.admin
    assert admin is not None
    hers = await link(home.editor, ann, there.origin)
    his = await link(home.viewer, admin, there.origin)
    path = f"/pages/{there.private_page}"
    assert (await home.viewer.client.get(f"/linked-servers/{his}{path}")).status_code == 200
    # As that server answers her: the page does not exist.
    refused = await home.editor.client.get(f"/linked-servers/{hers}{path}")
    assert refused.status_code == 404
    assert refused.json()["code"] == "linked.refused"
    assert "Secret" not in refused.text


async def test_the_way_back_belongs_to_the_session_that_left(
    home: World, there: There, api: Api
) -> None:
    ada = await there.server.person("Ann", there.workspace)
    redirect = await approve(ada, await start(home.editor, there.origin))
    # Someone else's browser, and another session of the same person.
    assert await come_back(home.viewer, redirect) == {"link_error": "expired"}
    again = api.client()
    _ok(await again.post("/auth/login", json={"email": home.editor.email, "password": PASSWORD}))
    elsewhere = await again.get(f"/linked-servers/callback?{urlsplit(redirect).query}")
    assert "link_error=expired" in elsewhere.headers["location"]
    assert await count(LinkedServer) == 0
    # The one that left, once.
    assert "linked" in await come_back(home.editor, redirect)
    assert await come_back(home.editor, redirect) == {"link_error": "expired"}


async def test_the_way_back_names_the_server_it_comes_from(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    redirect = await approve(ada, await start(home.editor, there.origin))
    query = parse_qs(urlsplit(redirect).query)
    assert query["iss"] == [there.origin]
    forged = redirect.replace("iss=http", "iss=https")
    assert await come_back(home.editor, forged) == {"link_error": "expired"}


# --- Tokens -------------------------------------------------------------------


async def test_tokens_are_encrypted_and_opened_by_this_server_only(
    home: World, there: There
) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server = await stored(await link(home.editor, ada, there.origin))
    assert server is not None
    for value in (server.access_token, server.refresh_token):
        assert "syna_o" not in value
        assert crypto.decrypt(value).startswith("syna_o")


async def test_the_token_of_a_link_opens_only_the_routes_open_to_links(
    home: World, there: There
) -> None:
    admin = there.server.admin
    assert admin is not None
    server = await stored(await link(home.editor, admin, there.origin))
    assert server is not None
    token = crypto.decrypt(server.access_token)
    schema = _ok(await admin.get("/openapi.json"))
    opened, asked = set(), 0
    async with there.server.client(headers={"Authorization": f"Bearer {token}"}) as direct:
        for path, methods in schema["paths"].items():
            if path.startswith("/api/v1/public/") or "/hooks/" in path:
                continue
            url = path.removeprefix("/api/v1")
            for name in [part[1:-1] for part in url.split("/") if part.startswith("{")]:
                url = url.replace(f"{{{name}}}", str(uuid.uuid4()))
            for method, operation in methods.items():
                if not operation.get("security") or "{" in url:
                    continue
                answer = await direct.request(method.upper(), url, json={})
                asked += 1
                if answer.status_code == 429:
                    pytest.fail("the limit of calls was reached before the end")
                code = answer.json().get("code") if answer.status_code == 403 else None
                if code != "linked.route_not_open":
                    opened.add((method.upper(), path.removeprefix("/api/v1")))
        mcp = await direct.post(
            f"{there.origin}/mcp", json={}, headers={"Accept": "application/json"}
        )
        assert mcp.status_code == 401
    assert asked > 400
    assert opened == {
        ("GET", "/linked/me"),
        ("GET", "/workspaces"),
        ("GET", "/workspaces/{workspace_id}/projects"),
        ("GET", "/workspaces/{workspace_id}/levels"),
        ("GET", "/projects/{project_id}/pages"),
        ("GET", "/pages/{page_id}"),
        ("GET", "/pages/{page_id}/children"),
        ("GET", "/pages/{page_id}/content"),
        ("GET", "/pages/{page_id}/references"),
        ("GET", "/attachments/{attachment_id}/content"),
        ("GET", "/databases/{database_id}"),
        ("GET", "/databases/{database_id}/query"),
        ("GET", "/database-rows/{row_id}"),
        ("PATCH", "/database-rows/{row_id}"),
        ("GET", "/search"),
        ("GET", "/notifications"),
        ("GET", "/notifications/counts"),
        ("POST", "/notifications/read"),
        ("PATCH", "/notifications/{notification_id}"),
    }


async def _expire_access(server_id: str, there: There) -> None:
    there.server.sql("UPDATE oauth_grants SET access_expires_at = now() - interval '1 minute'")
    async with SessionLocal() as session:
        await session.execute(
            update(LinkedServer)
            .where(LinkedServer.id == uuid.UUID(server_id))
            .values(access_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()


async def test_an_expired_token_is_renewed_once_for_many_requests(
    home: World, there: There
) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin)
    before = await stored(server_id)
    await _expire_access(server_id, there)
    url = f"/linked-servers/{server_id}/workspaces"
    answers = await asyncio.gather(*(home.editor.client.get(url) for _ in range(8)))
    assert {answer.status_code for answer in answers} == {200}
    after = await stored(server_id)
    assert before is not None
    assert after is not None
    assert after.refresh_token != before.refresh_token
    generation = there.server.sql("SELECT max(generation) FROM oauth_grants")
    assert generation == [(2,)]


async def test_a_token_refused_before_its_time_is_renewed(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin)
    there.server.sql("UPDATE oauth_grants SET access_expires_at = now() - interval '1 minute'")
    response = await home.editor.client.get(f"/linked-servers/{server_id}/workspaces")
    assert response.status_code == 200


async def test_a_link_ended_there_says_so_and_can_be_made_again(home: World, there: There) -> None:
    ada = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ada, there.origin)
    [token] = _ok(await ada.get("/auth/tokens"))
    assert "localhost:5180" in token["name"]
    assert (await ada.delete(f"/auth/tokens/{token['id']}")).status_code == 204
    editor = home.editor.client
    for _ in range(2):
        refused = await editor.get(f"/linked-servers/{server_id}/workspaces")
        assert refused.status_code == 409
        assert refused.json()["code"] == "linked.ended"
    server = await stored(server_id)
    assert server is not None
    assert server.access_token is None
    assert server.refresh_token is None
    assert _ok(await editor.get("/linked-servers"))[0]["state"] == "ended"
    assert await link(home.editor, ada, there.origin) == server_id
    assert (await editor.get(f"/linked-servers/{server_id}/workspaces")).status_code == 200


async def _expired(server_id: str, **values: object) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(LinkedServer)
            .where(LinkedServer.id == uuid.UUID(server_id))
            .values(access_expires_at=datetime.now(UTC), **values)
        )
        await session.commit()


async def _refreshed(there: There, client_id: str, refresh: str) -> httpx.Response:
    async with there.server.client() as http:
        return await http.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id,
                "resource": f"{there.origin}/api/v1",
            },
        )  # fmt: skip


async def test_a_link_goes_on_after_a_renewal_whose_answer_was_lost(
    home: World, there: There
) -> None:
    ann = await there.server.person("Ann", there.workspace)
    server_id = await link(home.editor, ann, there.origin)
    server = await stored(server_id)
    assert server is not None
    client_id, first = server.client_id, crypto.decrypt(server.refresh_token)
    lost = _ok(await _refreshed(there, client_id, first))
    # Here nobody read that answer: the token of before is all there is.
    await _expired(server_id)
    url = f"/linked-servers/{server_id}/workspaces"
    assert (await home.editor.client.get(url)).status_code == 200

    # Once: whoever comes again with the same token gets nothing.
    again = await _refreshed(there, client_id, first)
    assert (again.status_code, again.json()["error"]) == (400, "invalid_grant")
    assert (await home.editor.client.get(url)).status_code == 200
    # The answer that was lost was not: two hold the tokens of one link, and it ends.
    stolen = await _refreshed(there, client_id, lost["refresh_token"])
    assert (stolen.status_code, stolen.json()["error"]) == (400, "invalid_grant")
    assert (await home.editor.client.get(url)).json()["code"] == "linked.ended"


async def test_a_renewal_is_not_repeated_after_its_time(home: World, there: There) -> None:
    ann = await there.server.person("Ann", there.workspace)
    email = await _email(ann)
    server = await stored(await link(home.editor, ann, there.origin))
    assert server is not None
    first = crypto.decrypt(server.refresh_token)
    _ok(await _refreshed(there, server.client_id, first))
    there.server.sql("UPDATE oauth_spent_refresh_tokens SET rotated_at = now() - interval '61 s'")
    late = await _refreshed(there, server.client_id, first)
    assert (late.status_code, late.json()["error"]) == (400, "invalid_grant")
    assert _grants(there, email) == 0


# --- Leaving ------------------------------------------------------------------


def _grants(there: There, client_email: str | None = None) -> int:
    return there.server.sql(
        "SELECT count(*) FROM oauth_grants g JOIN personal_access_tokens t ON t.id = g.token_id "
        "JOIN users u ON u.id = t.user_id WHERE u.email LIKE %s",
        client_email or "%",
    )[0][0]


async def _email(client: httpx.AsyncClient) -> str:
    return _ok(await client.get("/auth/me"))["user"]["email"]


async def test_unlinking_forgets_the_tokens_here_and_ends_them_there(
    home: World, there: There, api: Api
) -> None:
    ada = await there.server.person("Ann", there.workspace)
    email = await _email(ada)
    server_id = await link(home.editor, ada, there.origin)
    assert _grants(there, email) == 1
    gone = _ok(await home.editor.client.delete(f"/linked-servers/{server_id}"))
    assert gone == {"told": True}
    assert _grants(there, email) == 0
    assert await count(LinkedServer) == 0
    assert await count(LinkedServerRevocation) == 0
    actions = [event["action"] for event in await api.audit(home.owner)]
    assert actions[:2] == ["linked_server.unlink", "linked_server.link"]
    assert there.server.admin is not None
    told = _ok(await there.server.admin.get("/instance/audit", params={"limit": 20}))["items"]
    linked = [event for event in told if event["metadata"].get("linked")]
    assert linked[0]["action"] == "token.create"
    assert "token.revoke" in [event["action"] for event in told]


async def test_a_server_that_was_off_is_told_later(
    home: World, there: There, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada = await there.server.person("Ann", there.workspace)
    email = await _email(ada)
    server_id = await link(home.editor, ada, there.origin)
    with monkeypatch.context() as off:
        off.setattr(get_settings(), "linked_allowed_hosts", [])
        gone = _ok(await home.editor.client.delete(f"/linked-servers/{server_id}"))
    assert gone == {"told": False}
    assert await count(LinkedServer) == 0
    assert _grants(there, email) == 1
    await retry_linked_revocations.func()
    assert _grants(there, email) == 1, "it waits before it tries again"
    async with SessionLocal() as session:
        await session.execute(text("UPDATE linked_server_revocations SET next_attempt_at = now()"))
        await session.commit()
    await retry_linked_revocations.func()
    assert _grants(there, email) == 0
    assert await count(LinkedServerRevocation) == 0


async def _tell() -> None:
    """What the worker does with the jobs of the links that ended."""
    async with SessionLocal() as session:
        waiting = list(await session.scalars(select(LinkedServerRevocation.id)))
    for revocation_id in waiting:
        await service.settle(revocation_id)


_BY_COMMAND = {
    "reset-password": None,
    "reset-two-step": "UPDATE users SET totp_secret = 'x' WHERE email = '{email}'",
    "remove-passkeys": "UPDATE sessions SET method = 'passkey' WHERE user_id ="
    " (SELECT id FROM users WHERE email = '{email}')",
}


async def _by_command(why: str, email: str, sql: Callable, env: dict | None = None) -> None:
    if (before := _BY_COMMAND[why]) is not None:
        sql(before.format(email=email))
    await asyncio.to_thread(command, "admin", why, email, env=env, stdin="a-brand-new-password\n")


def _sql(statement: str) -> None:
    with psycopg.connect(_dsn(TEST_DATABASE_URL.database), autocommit=True) as conn:
        conn.execute(statement)


@pytest.mark.parametrize(
    "why", ["password", "deactivated", "switch", "host", "signed out", *_BY_COMMAND]
)
async def test_a_link_stops_at_once_here(home: World, there: There, why: str) -> None:
    ada = await there.server.person("Ann", there.workspace)
    email = await _email(ada)
    server_id = await link(home.editor, ada, there.origin)
    waiting = await start(home.editor, there.origin)
    editor, owner = home.editor.client, home.owner.client
    if why == "password":
        changed = await editor.post(
            "/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "another-long-password"},
        )
        assert changed.status_code == 204
        assert (await editor.get(f"/linked-servers/{server_id}/workspaces")).status_code == 404
        assert await count(LinkedServerAttempt) == 0
    elif why == "deactivated":
        _ok(await owner.patch(f"/instance/users/{home.editor.id}", json={"is_active": False}))
    elif why == "signed out":
        assert (await editor.delete("/auth/sessions")).status_code == 204
    elif why in _BY_COMMAND:
        await _by_command(why, home.editor.email, _sql)
    elif why == "switch":
        _ok(await owner.patch("/instance/settings", json={"linking": "off"}))
        refused = await editor.post("/linked-servers", json={"address": there.origin})
        assert refused.json()["code"] == "linked.disabled"
        assert await come_back(home.editor, await approve(ada, waiting)) == {
            "link_error": "disabled"
        }
    else:
        hosts = {"linking": "hosts", "linking_hosts": ["Syna.Example.org "]}
        settings = _ok(await owner.patch("/instance/settings", json=hosts))
        assert settings["linking_hosts"] == ["syna.example.org"]
        refused = await editor.post("/linked-servers", json={"address": there.origin})
        assert refused.json()["code"] == "linked.host_not_allowed"
    assert await count(LinkedServer) == 0
    await _tell()
    assert _grants(there, email) == 0


@pytest.mark.parametrize("why", ["password", "deactivated", "switch", "signed out", *_BY_COMMAND])
async def test_a_link_stops_at_once_there(home: World, there: There, why: str) -> None:
    ada = await there.server.person("Ann", there.workspace)
    email = await _email(ada)
    server_id = await link(home.editor, ada, there.origin)
    # An app connected to the MCP server is not a link: it stays.
    agent = _ok(await ada.post("/auth/tokens", json={"name": "agent", "read_only": True}))
    admin = there.server.admin
    assert admin is not None
    if why == "password":
        changed = await ada.post(
            "/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "another-long-password"},
        )
        assert changed.status_code == 204
    elif why == "deactivated":
        user = _ok(await ada.get("/auth/me"))["user"]["id"]
        _ok(await admin.patch(f"/instance/users/{user}", json={"is_active": False}))
    elif why == "signed out":
        assert (await ada.delete("/auth/sessions")).status_code == 204
    elif why in _BY_COMMAND:
        await _by_command(why, email, there.server.sql, there.server.env)
    else:
        await there.server.accept_links(False)
        greeting = await admin.get("/linked/hello")
        assert greeting.status_code == 404
        refused = await home.editor.client.post("/linked-servers", json={"address": there.origin})
        assert refused.json()["code"] == "linked.not_accepting"
    assert _grants(there, email) == 0
    refused = await home.editor.client.get(f"/linked-servers/{server_id}/workspaces")
    assert refused.json()["code"] == "linked.ended"
    if why == "password":
        kept = [token["id"] for token in _ok(await ada.get("/auth/tokens"))]
        assert kept == [agent["id"]]


async def test_off_is_the_default_on_both_sides(world: World, there: There) -> None:
    settings = _ok(await world.owner.client.get("/instance/settings"))
    assert settings["linking"] == "off"
    assert settings["accept_links"] is False
    assert (await world.owner.client.get("/linked/hello")).status_code == 404
    refused = await world.owner.client.post("/linked-servers", json={"address": there.origin})
    assert refused.json()["code"] == "linked.disabled"
    instance = _ok(await world.owner.client.get("/instance"))
    assert "linked_servers" not in instance["capabilities"]


async def test_a_client_of_the_mcp_server_does_not_get_a_link(there: There) -> None:
    """The scope, the resource and the address of the way back hold together."""
    async with httpx.AsyncClient(base_url=there.origin) as http:
        registered = await http.post(
            "/api/v1/oauth/register",
            json={
                "client_name": "Agent",
                "redirect_uris": ["https://agent.example/callback"],
                "token_endpoint_auth_method": "none",
            },
        )
        asked = {
            "response_type": "code",
            "client_id": registered.json()["client_id"],
            "redirect_uri": "https://agent.example/callback",
            "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            "code_challenge_method": "S256",
        }
        for scope, resource in (
            ("linked", f"{there.origin}/api/v1"),
            ("linked", f"{there.origin}/mcp"),
            ("mcp", f"{there.origin}/api/v1"),
            ("linked", None),
        ):
            params = asked | {"scope": scope} | ({"resource": resource} if resource else {})
            answer = await http.get("/api/v1/oauth/authorize", params=params)
            assert "/oauth/error?" in answer.headers["location"], (scope, resource)


async def test_conversations_stay_out_of_a_link(home: World, there: There) -> None:
    """Also of the notifications and of the search, which have them for the person there."""
    admin = there.server.admin
    assert admin is not None
    ann = await there.server.person("Ann", there.workspace)
    me = _ok(await ann.get("/auth/me"))["user"]["id"]
    direct = _ok(
        await admin.post(
            f"/workspaces/{there.workspace}/direct-conversations", json={"user_ids": [me]}
        )
    )
    _ok(
        await admin.post(
            f"/conversations/{direct['id']}/messages",
            json={"body": "zebra plan"},
        )
    )
    about = [
        {"type": "text", "text": "look ", "marks": []},
        {"type": "userMention", "attrs": {"userId": me}},
    ]
    _ok(
        await admin.post(
            "/comment-threads",
            json={"target_type": "page", "target_id": there.page, "body": about},
        )
    )
    # The person there has both.
    kinds = {item["kind"] for item in _ok(await ann.get("/notifications"))["items"]}
    assert kinds == {"direct_message", "comment_mention"}

    base = f"/linked-servers/{await link(home.editor, ann, there.origin)}"
    seen = _ok(await home.editor.client.get(f"{base}/notifications"))
    assert [item["kind"] for item in seen["items"]] == ["comment_mention"]
    assert seen["items"][0]["source"] == {"type": "page", "id": there.page}
    assert seen["items"][0]["path"].startswith("/w/")
    assert _ok(await home.editor.client.get(f"{base}/notifications/count")) == {"total": 1}
    assert "zebra" not in str(seen)
    found = _ok(await home.editor.client.get(f"{base}/search", params={"q": "zebra"}))
    assert found["hits"] == []
    # Read from here, read there.
    read = {"notification_id": seen["items"][0]["id"]}
    marked = await home.editor.client.post(f"{base}/notifications/read", json=read)
    assert marked.status_code == 204
    assert _ok(await ann.get("/notifications/counts"))["total"] == 1
