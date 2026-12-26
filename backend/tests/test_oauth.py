"""OAuth for the MCP server: metadata, registration, consent, tokens, refresh and revocation."""

import asyncio
import base64
import dataclasses
import hashlib
import json
import secrets
import string
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx2
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

from syna import oauth
from syna.auth import service as auth_service
from syna.auth.models import PersonalAccessToken, UserSession
from syna.auth.principal import Principal, principal_of_token, principal_of_user
from syna.auth.token_usage import flush_token_usage
from syna.config import get_settings
from syna.db import SessionLocal
from syna.main import create_app
from syna.mcp import tools as mcp_tools
from syna.mcp.server import endpoint, rate_limit
from syna.memory.models import MemoryItem
from syna.oauth import endpoints as oauth_endpoints
from syna.oauth import provider as oauth_provider
from syna.oauth.models import (
    OAuthAuthorization,
    OAuthClient,
    OAuthGrant,
    OAuthSpentRefreshToken,
)
from syna.oauth.provider import connection_name
from syna.realtime.hub import CLOSE_UNAUTHENTICATED
from syna.security import OAUTH_REFRESH_PREFIX, hash_token, new_token

from .conftest import Actor, Api, Streams, World
from .mcp_support import BASE_URL, MCP_URL, call, connect, http_client, ok
from .messaging import create_channel
from .migration_support import run_migration
from .test_guests import invite_guest
from .test_two_step import enrol

ACCEPT = {"Accept": "application/json, text/event-stream"}
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
BASE64URL = string.ascii_uppercase + string.ascii_lowercase + string.digits + "-_"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "raw-test", "version": "1"},
    },
}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()
    oauth_endpoints.registrations.clear()


async def post_mcp(token: str | None = None, **headers: str):
    async with endpoint.running(), http_client(token, **ACCEPT, **headers) as http:
        return await http.post(MCP_URL, json=INITIALIZE)


async def direct_grant(
    actor: Actor,
    *,
    workspace_id: str | None = None,
    read_only: bool = False,
    include_conversations: bool = False,
) -> tuple[str, uuid.UUID]:
    """A grant made without the flow, for what does not depend on it: its access token and id."""
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        client = OAuthClient(registration={"client_name": "Test client"})
        session.add(client)
        await session.flush()
        pat, token = await auth_service.create_access_token(
            session,
            await principal_of_user(session, actor.id),
            name="Test client (https://client.example)",
            workspace_id=uuid.UUID(workspace_id) if workspace_id else None,
            read_only=read_only,
            expires_at=now + oauth.REFRESH_IDLE_LIFETIME,
            project_ids=None,
            max_level_rank=None,
            include_conversations=include_conversations,
            oauth=True,
        )
        session.add(
            OAuthGrant(
                token_id=pat.id,
                client_id=client.id,
                refresh_hash=hash_token(new_token(OAUTH_REFRESH_PREFIX)),
                family_hash=hash_token(new_token()),
                access_expires_at=now + oauth.ACCESS_TOKEN_LIFETIME,
                resource=MCP_URL,
                scopes=[oauth.SCOPE],
            )
        )
        await session.commit()
    return token, pat.id


async def expire_access(token_id: uuid.UUID) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(OAuthGrant)
            .where(OAuthGrant.token_id == token_id)
            .values(access_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()


# --- Access tokens ----------------------------------------------------------


async def test_an_access_token_opens_the_mcp_server_only(
    api: Api, world: World, streams: Streams
) -> None:
    token, _ = await direct_grant(world.editor)
    assert token.startswith("syna_oat_")
    async with connect(token) as client:
        assert (await ok(client, "list_workspaces")).data

    rest = api.client(headers={"Authorization": f"Bearer {token}"})
    refused = await rest.get("/auth/me")
    assert refused.status_code == 401
    assert refused.json()["code"] == "auth.invalid_token"

    async with ws_connect(
        streams.url, additional_headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        with pytest.raises(ConnectionClosed) as closed:
            await socket.recv()
    assert closed.value.rcvd.code == CLOSE_UNAUTHENTICATED


async def test_an_expired_access_token_is_refused(api: Api, world: World) -> None:
    token, token_id = await direct_grant(world.editor)
    assert (await post_mcp(token)).status_code == 200
    await expire_access(token_id)
    refused = await post_mcp(token)
    assert refused.status_code == 401
    assert refused.json()["code"] == "auth.invalid_token"
    # The grant itself lives on: work it started keeps its principal.
    async with SessionLocal() as session:
        assert await principal_of_token(session, token_id) is not None


async def test_an_access_token_keeps_the_limits_of_its_grant(api: Api, world: World) -> None:
    token, _ = await direct_grant(world.editor, workspace_id=world.acme, read_only=True)
    async with connect(token) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        workspaces = (await ok(client, "list_workspaces")).data
    assert "create_note" not in names
    assert "list_conversations" not in names
    assert [workspace["id"] for workspace in workspaces["workspaces"]] == [world.acme]


# --- Metadata ---------------------------------------------------------------


async def test_the_mcp_server_points_to_its_metadata(api: Api, world: World) -> None:
    refused = await post_mcp()
    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    assert challenge == (
        'Bearer realm="syna", resource_metadata="'
        'http://localhost:5180/.well-known/oauth-protected-resource/mcp", scope="mcp"'
    )
    async with http_client() as http:
        for path in (
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/oauth-protected-resource",
        ):
            resource = await http.get(path)
            assert resource.status_code == 200
            assert resource.json() == {
                "resource": "http://localhost:5180/mcp",
                "authorization_servers": ["http://localhost:5180"],
                "bearer_methods_supported": ["header"],
                "scopes_supported": ["mcp"],
                "resource_name": "Syna",
            }
        server = (await http.get("/.well-known/oauth-authorization-server")).json()
    assert server == {
        "issuer": "http://localhost:5180",
        "authorization_endpoint": "http://localhost:5180/api/v1/oauth/authorize",
        "token_endpoint": "http://localhost:5180/api/v1/oauth/token",
        "registration_endpoint": "http://localhost:5180/api/v1/oauth/register",
        "scopes_supported": ["mcp"],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": [
            "none",
            "client_secret_post",
            "client_secret_basic",
        ],
        "code_challenge_methods_supported": ["S256"],
        "authorization_response_iss_parameter_supported": True,
    }


async def test_metadata_answers_any_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    # Also when the web application has CORS origins of its own.
    monkeypatch.setattr(get_settings(), "cors_origins", ["https://app.example"])
    application = create_app()
    preflight = {
        "Origin": "https://client.example",
        "Access-Control-Request-Method": "GET",
    }
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=application), base_url=BASE_URL
    ) as http:
        for path in (
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            allowed = await http.options(path, headers=preflight)
            assert allowed.status_code == 200
            assert allowed.headers["access-control-allow-origin"] == "*"
            assert "access-control-allow-credentials" not in allowed.headers
        # The API keeps the origins of the web application.
        refused = await http.options("/api/v1/auth/me", headers=preflight)
        assert refused.status_code == 400


# --- The flow ---------------------------------------------------------------

REDIRECT = "https://client.example/callback"


def pkce() -> tuple[str, str]:
    """A code verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def register(http: httpx2.AsyncClient, **fields) -> dict:
    response = await http.post(
        "/api/v1/oauth/register",
        json={
            "client_name": "Test client",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "none",
            **fields,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def authorize(
    http: httpx2.AsyncClient,
    client_id: str,
    challenge: str | None,
    *,
    redirect_uri: str | None = REDIRECT,
    resource: str | None = MCP_URL,
    **extra: str,
) -> httpx2.Response:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "the-state",
        "resource": resource,
        **extra,
    }
    return await http.get(
        "/api/v1/oauth/authorize", params={k: v for k, v in params.items() if v is not None}
    )


def query(location: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(location).query).items()}


def request_of(response: httpx2.Response) -> str:
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("http://localhost:5180/oauth/consent?")
    return query(location)["request"]


async def exchange(
    http: httpx2.AsyncClient, client_id: str, code: str, verifier: str, **extra: str
) -> httpx2.Response:
    return await http.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
            "resource": MCP_URL,
            **extra,
        },
    )


async def approve(actor: Actor, request_id: str, **choices) -> httpx2.Response:
    body = {"workspace_id": None, "read_only": False, "include_conversations": False, **choices}
    return await actor.client.post(f"/oauth/requests/{request_id}/approve", json=body)


async def approved_code(actor: Actor, request_id: str, **choices) -> str:
    response = await approve(actor, request_id, **choices)
    assert response.status_code == 200, response.text
    redirect = response.json()["redirect_to"]
    assert redirect.startswith(f"{REDIRECT}?")
    return query(redirect)["code"]


@dataclass
class Grant:
    client_id: str
    access: str
    refresh: str
    token_id: str


async def oauth_flow(actor: Actor, **choices) -> Grant:
    """Register a client, ask, approve as ``actor`` and exchange the code."""
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        request_id = request_of(await authorize(http, client["client_id"], challenge))
        code = await approved_code(actor, request_id, **choices)
        response = await exchange(http, client["client_id"], code, verifier)
    assert response.status_code == 200, response.text
    tokens = response.json()
    listed = (await actor.client.get("/auth/tokens")).json()
    return Grant(
        client["client_id"], tokens["access_token"], tokens["refresh_token"], listed[0]["id"]
    )


async def test_a_client_connects_with_the_choices_of_the_consent_page(
    api: Api, world: World
) -> None:
    async with http_client() as http:
        client = await register(http)
        assert "client_secret" not in client
        verifier, challenge = pkce()
        request_id = request_of(await authorize(http, client["client_id"], challenge))

        shown = await world.editor.client.get(f"/oauth/requests/{request_id}")
        assert shown.status_code == 200
        assert shown.json() | {"expires_at": None} == {
            "client_name": "Test client",
            "client_uri": None,
            "redirect_uri": REDIRECT,
            "redirect_origin": "https://client.example",
            "local_app": False,
            "linked_server": False,
            "expires_at": None,
        }
        response = await approve(
            world.editor,
            request_id,
            workspace_id=world.acme,
            read_only=True,
            include_conversations=True,
        )
        assert response.status_code == 200, response.text
        returned = query(response.json()["redirect_to"])
        assert set(returned) == {"code", "state", "iss"}
        assert (returned["state"], returned["iss"]) == ("the-state", "http://localhost:5180")
        # Answered: the request is gone.
        again = await approve(world.editor, request_id)
        assert again.status_code == 404
        assert again.json()["code"] == "oauth.request_not_found"

        tokens = await exchange(http, client["client_id"], returned["code"], verifier)
        assert tokens.status_code == 200, tokens.text
        body = tokens.json()
        assert body["access_token"].startswith("syna_oat_")
        assert body["refresh_token"].startswith("syna_ort_")
        assert (body["token_type"], body["expires_in"], body["scope"]) == ("Bearer", 3600, "mcp")
        assert tokens.headers["cache-control"] == "no-store"

    await api.token(world.editor, name="Script")
    pat, listed = sorted(
        (await world.editor.client.get("/auth/tokens")).json(), key=lambda token: token["oauth"]
    )
    assert pat["oauth"] is False
    assert listed["oauth"] is True
    assert listed["name"] == "Test client (https://client.example)"
    assert (listed["workspace_id"], listed["read_only"], listed["include_conversations"]) == (
        world.acme,
        True,
        True,
    )
    assert (listed["project_ids"], listed["max_level_rank"], listed["suffix"]) == (None, None, None)
    expires = datetime.fromisoformat(listed["expires_at"])
    assert timedelta(days=29) < expires - datetime.now(UTC) <= timedelta(days=30)
    created = await api.audit(world.owner, world.acme, action="token.create")
    assert created[0]["metadata"]["oauth"] is True

    async with connect(body["access_token"]) as mcp:
        names = {tool.name for tool in (await mcp.list_tools()).tools}
    assert "create_note" not in names
    assert "list_conversations" in names


async def test_what_a_grant_writes_is_audited_and_counted(
    api: Api, world: World, db: AsyncSession
) -> None:
    grant = await oauth_flow(world.editor)
    async with connect(grant.access) as mcp:
        names = {tool.name for tool in (await mcp.list_tools()).tools}
        assert "create_note" in names
        assert "list_conversations" not in names
        await ok(mcp, "create_note", project_id=world.general, text="From a client")
    [event] = await api.audit(world.owner, world.acme, action="mcp.write")
    assert event["actor"]["token_id"] == grant.token_id
    assert event["metadata"]["client_name"]
    await flush_token_usage()
    pat = await db.get(PersonalAccessToken, uuid.UUID(grant.token_id))
    assert pat.mcp_calls == 1
    assert pat.last_used_at is not None


async def test_a_confidential_client_authenticates_at_the_token_endpoint(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with http_client() as http:
        client = await register(http, token_endpoint_auth_method="client_secret_post")
        secret = client["client_secret"]
        stored = await db.get(OAuthClient, uuid.UUID(client["client_id"]))
        assert stored.client_secret
        assert secret not in stored.client_secret
        assert "client_secret" not in stored.registration

        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        without = await exchange(http, client["client_id"], code, verifier)
        assert (without.status_code, without.json()["error"]) == (401, "invalid_client")
        wrong = await exchange(http, client["client_id"], code, verifier, client_secret="nope")
        assert wrong.status_code == 401
        right = await exchange(http, client["client_id"], code, verifier, client_secret=secret)
        assert right.status_code == 200, right.text


@pytest.mark.parametrize(
    "uri",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "file:///etc/passwd",
        "http://client.example/callback",
        "https://client.example/callback#fragment",
    ],
)
async def test_unsafe_redirects_are_refused(uri: str) -> None:
    async with http_client() as http:
        response = await http.post(
            "/api/v1/oauth/register", json={"client_name": "Bad", "redirect_uris": [uri]}
        )
    assert response.status_code == 400
    assert response.json()["error"] in {"invalid_redirect_uri", "invalid_client_metadata"}


async def test_loopback_and_app_redirects_are_accepted() -> None:
    async with http_client() as http:
        for uri in ("http://localhost:3334/cb", "http://127.0.0.1/cb", "cursor://syna/cb"):
            await register(http, redirect_uris=[uri])


async def test_registrations_are_limited_per_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oauth_endpoints.registrations, "limit", 2)
    async with http_client() as http:
        await register(http)
        await register(http)
        refused = await http.post("/api/v1/oauth/register", json={"redirect_uris": [REDIRECT]})
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1


async def test_clients_never_used_are_forgotten(db: AsyncSession) -> None:
    async with http_client() as http:
        old = await register(http)
        await db.execute(
            update(OAuthClient).values(created_at=datetime.now(UTC) - timedelta(days=31))
        )
        await db.commit()
        fresh = await register(http)
    ids = {str(id) for id in await db.scalars(select(OAuthClient.id))}
    assert ids == {fresh["client_id"]}
    assert old["client_id"] not in ids


async def test_the_token_and_registration_endpoints_answer_any_origin() -> None:
    preflight = {"Origin": "https://client.example", "Access-Control-Request-Method": "POST"}
    async with http_client() as http:
        for path in ("/api/v1/oauth/token", "/api/v1/oauth/register"):
            allowed = await http.options(path, headers=preflight)
            assert allowed.status_code == 200
            assert allowed.headers["access-control-allow-origin"] == "*"


async def test_bad_authorization_requests_stay_on_syna(api: Api, world: World) -> None:
    """Anyone can register a client: before the person answers, the browser is never sent to
    its callback, and a refusal is told on a page of Syna."""
    async with http_client() as http:
        client = await register(http)
        client_id = client["client_id"]
        _, challenge = pkce()

        def refused(response: httpx2.Response) -> str:
            assert response.status_code == 302
            location = response.headers["location"]
            assert location.startswith("http://localhost:5180/oauth/error?"), location
            assert set(query(location)) == {"error"}
            return query(location)["error"]

        assert refused(await authorize(http, str(uuid.uuid4()), challenge)) == "invalid_request"
        elsewhere = await authorize(
            http, client_id, challenge, redirect_uri="https://evil.example/"
        )
        assert refused(elsewhere) == "invalid_request"
        assert refused(await authorize(http, client_id, None)) == "invalid_request"
        plain = await authorize(http, client_id, challenge, code_challenge_method="plain")
        assert refused(plain) == "invalid_request"
        other = await authorize(http, client_id, challenge, resource="https://other.example/mcp")
        assert refused(other) == "invalid_target"
        wrong_type = await authorize(http, client_id, challenge, response_type="token")
        assert refused(wrong_type) == "unsupported_response_type"

        await world.owner.client.patch("/instance/settings", json={"mcp_enabled": False})
        assert refused(await authorize(http, client_id, challenge)) == "temporarily_unavailable"


async def test_answering_needs_the_page_of_syna_itself(api: Api, world: World) -> None:
    """Approve and deny are answers the person gives on the consent page: never from another
    site with their cookie, never by following a link."""
    async with http_client() as http:
        client = await register(http)
        request_id = request_of(await authorize(http, client["client_id"], pkce()[1]))
    cross_site = {"Origin": "https://evil.example"}
    body = {"workspace_id": None, "read_only": False, "include_conversations": False}
    approved = await world.editor.client.post(
        f"/oauth/requests/{request_id}/approve", json=body, headers=cross_site
    )
    denied = await world.editor.client.post(
        f"/oauth/requests/{request_id}/deny", headers=cross_site
    )
    for refused in (approved, denied):
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.cross_site_request")
    followed = await world.editor.client.get(f"/oauth/requests/{request_id}/deny")
    assert followed.status_code == 405
    # The request still waits for the person.
    assert (await world.editor.client.get(f"/oauth/requests/{request_id}")).status_code == 200


async def test_consent_needs_a_member_signed_in_in_the_browser(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        request_id = request_of(await authorize(http, client["client_id"], challenge))

    token_client, _ = await api.token(world.editor)
    with_token = await token_client.get(f"/oauth/requests/{request_id}")
    assert (with_token.status_code, with_token.json()["code"]) == (403, "auth.session_required")
    assert (await api.client().get(f"/oauth/requests/{request_id}")).status_code == 401

    channel = await create_channel(world.editor, world.general, "partners")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    as_guest = await approve(guest, request_id)
    assert (as_guest.status_code, as_guest.json()["code"]) == (403, "permission.guest_not_allowed")

    unreachable = await approve(world.outsider, request_id, workspace_id=world.acme)
    assert unreachable.status_code == 404

    secret, _ = await enrol(world.editor)
    await db.execute(
        update(UserSession).values(two_step_at=datetime.now(UTC) - timedelta(minutes=11))
    )
    await db.commit()
    late = await approve(world.editor, request_id)
    assert (late.status_code, late.json()["code"]) == (403, "auth.two_step_confirmation_required")
    assert secret

    missing = await world.editor.client.get(f"/oauth/requests/{uuid.uuid4()}")
    assert (missing.status_code, missing.json()["code"]) == (404, "oauth.request_not_found")


async def test_denying_sends_the_client_back_with_an_error(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        request_id = request_of(await authorize(http, client["client_id"], challenge))
    denied = await world.editor.client.post(f"/oauth/requests/{request_id}/deny")
    assert denied.status_code == 200
    assert query(denied.json()["redirect_to"]) == {
        "error": "access_denied",
        "state": "the-state",
        "iss": "http://localhost:5180",
    }
    assert (await world.editor.client.get(f"/oauth/requests/{request_id}")).status_code == 404
    assert (await world.editor.client.get("/auth/tokens")).json() == []


async def test_codes_are_bound_to_their_verifier_redirect_and_time(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with http_client() as http:
        client = await register(http, redirect_uris=[REDIRECT, "https://client.example/other"])
        client_id = client["client_id"]
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client_id, challenge))
        )

        wrong_verifier = await exchange(http, client_id, code, pkce()[0])
        assert wrong_verifier.json()["error"] == "invalid_grant"
        wrong_redirect = await exchange(
            http, client_id, code, verifier, redirect_uri="https://client.example/other"
        )
        assert wrong_redirect.status_code == 400
        other = await register(http)
        foreign = await exchange(http, other["client_id"], code, verifier)
        assert foreign.json()["error"] == "invalid_grant"

        await db.execute(
            update(OAuthAuthorization).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
        expired = await exchange(http, client_id, code, verifier)
        assert expired.json()["error"] == "invalid_grant"
    assert (await world.editor.client.get("/auth/tokens")).json() == []


async def test_the_connection_name_carries_the_full_redirect_origin() -> None:
    assert connection_name({"client_name": "ChatGPT"}, "https://chatgpt.com/cb") == (
        "ChatGPT (https://chatgpt.com)"
    )
    # An app on the device says so by its scheme, and a port other than the default shows.
    assert connection_name({}, "cursor://syna/cb") == "MCP client (cursor://syna)"
    assert connection_name({}, "http://127.0.0.1:33418/cb") == "MCP client (http://127.0.0.1:33418)"
    assert connection_name({}, "HTTPS://Chat.Example:443/cb") == "MCP client (https://chat.example)"
    long = connection_name({"client_name": "x" * 300 + "\n\u202e"}, "https://a.example/cb")
    assert len(long) == 120
    assert long.endswith("x (https://a.example)")
    # A long host is cut in the middle: the domain that controls it stays visible.
    host = "chatgpt.com." + "a" * 100 + ".attacker.example"
    shortened = connection_name({"client_name": "ChatGPT"}, f"https://{host}/cb")
    assert len(shortened) <= 120
    assert shortened.startswith("ChatGPT (https://chatgpt.com.")
    assert shortened.endswith("aaaa.attacker.example)")
    assert "…" in shortened


async def test_consent_shows_an_app_on_the_device_for_what_it_is(api: Api, world: World) -> None:
    async with http_client() as http:
        for uri, origin, local in (
            ("cursor://anysphere.cursor/oauth", "cursor://anysphere.cursor", True),
            ("http://localhost:33418/callback", "http://localhost:33418", True),
            ("https://chatgpt.com/connector/oauth/x", "https://chatgpt.com", False),
        ):
            client = await register(http, client_name="ChatGPT", redirect_uris=[uri])
            request_id = request_of(
                await authorize(http, client["client_id"], pkce()[1], redirect_uri=uri)
            )
            shown = (await world.editor.client.get(f"/oauth/requests/{request_id}")).json()
            assert (shown["redirect_origin"], shown["local_app"]) == (origin, local)


# --- Refresh and revocation -------------------------------------------------


async def refresh(grant: Grant, token: str | None = None, **extra: str) -> httpx2.Response:
    async with http_client() as http:
        return await http.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": grant.client_id,
                "refresh_token": token or grant.refresh,
                **extra,
            },
        )


async def refreshed(grant: Grant) -> Grant:
    response = await refresh(grant)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["expires_in"], body["scope"]) == (3600, "mcp")
    return Grant(grant.client_id, body["access_token"], body["refresh_token"], grant.token_id)


async def rotated_ago(spent: Grant, seconds: int) -> None:
    """Make the refresh token of ``spent`` look replaced ``seconds`` ago."""
    async with SessionLocal() as session:
        await session.execute(
            update(OAuthSpentRefreshToken)
            .where(OAuthSpentRefreshToken.token_hash == hash_token(spent.refresh))
            .values(rotated_at=datetime.now(UTC) - timedelta(seconds=seconds))
        )
        await session.commit()


async def test_a_refresh_rotates_both_tokens(api: Api, world: World) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    assert {second.access, second.refresh}.isdisjoint({first.access, first.refresh})
    assert (await post_mcp(first.access)).status_code == 401
    assert (await post_mcp(second.access)).status_code == 200

    # A retry of the same refresh (a lost response) is refused, and the grant lives on.
    retried = await refresh(first)
    assert (retried.status_code, retried.json()["error"]) == (400, "invalid_grant")
    assert (await post_mcp(second.access)).status_code == 200
    third = await refreshed(second)
    assert (await post_mcp(third.access)).status_code == 200
    [listed] = (await world.editor.client.get("/auth/tokens")).json()
    assert listed["id"] == first.token_id

    other = await oauth_flow(world.editor)
    assert (await refresh(other, third.refresh)).json()["error"] == "invalid_grant"


async def test_a_late_reuse_of_a_refresh_token_revokes_the_grant(api: Api, world: World) -> None:
    first = await oauth_flow(world.editor, workspace_id=world.acme)
    second = await refreshed(first)
    await rotated_ago(first, 61)

    reused = await refresh(first)
    assert (reused.status_code, reused.json()["error"]) == (400, "invalid_grant")
    assert (await world.editor.client.get("/auth/tokens")).json() == []
    assert (await post_mcp(second.access)).status_code == 401
    assert (await refresh(second)).json()["error"] == "invalid_grant"
    [revoked] = await api.audit(world.owner, world.acme, action="token.revoke")
    assert revoked["target_id"] == first.token_id
    assert revoked["metadata"]["name"] == "Test client (https://client.example)"


async def test_a_grant_ends_after_thirty_days_without_a_refresh(
    api: Api, world: World, db: AsyncSession
) -> None:
    grant = await oauth_flow(world.editor)
    token_id = uuid.UUID(grant.token_id)
    await db.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == token_id)
        .values(expires_at=datetime.now(UTC) + timedelta(days=1))
    )
    await db.commit()
    # Every refresh pushes the end forward.
    grant = await refreshed(grant)
    [listed] = (await world.editor.client.get("/auth/tokens")).json()
    left = datetime.fromisoformat(listed["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=29) < left <= timedelta(days=30)

    await db.execute(
        update(PersonalAccessToken)
        .where(PersonalAccessToken.id == token_id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    assert (await refresh(grant)).json()["error"] == "invalid_grant"
    assert (await post_mcp(grant.access)).status_code == 401
    # Listed as expired, like a personal access token.
    [listed] = (await world.editor.client.get("/auth/tokens")).json()
    assert datetime.fromisoformat(listed["expires_at"]) < datetime.now(UTC)


@pytest.mark.parametrize("how", ["revoked", "removed", "deactivated"])
async def test_revoking_ends_the_access_and_the_refresh(api: Api, world: World, how: str) -> None:
    grant = await oauth_flow(world.editor, workspace_id=world.acme)
    if how == "revoked":
        response = await world.editor.client.delete(f"/auth/tokens/{grant.token_id}")
    elif how == "removed":
        response = await world.owner.client.delete(
            f"/workspaces/{world.acme}/members/{world.editor.id}"
        )
    else:
        response = await world.owner.client.patch(
            f"/instance/users/{world.editor.id}", json={"is_active": False}
        )
    assert response.status_code in (200, 204), response.text
    assert (await post_mcp(grant.access)).status_code == 401
    assert (await refresh(grant)).json()["error"] == "invalid_grant"


# --- One issuer, one resource, one scope -------------------------------------


async def test_the_issuer_is_the_same_in_discovery_and_redirects(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "HTTPS://Syna.Example:443/")
    async with http_client() as http:
        server = (await http.get("/.well-known/oauth-authorization-server")).json()
        resource = (await http.get("/.well-known/oauth-protected-resource/mcp")).json()
        client = await register(http)
        _, challenge = pkce()
        started = await authorize(
            http, client["client_id"], challenge, resource="https://syna.example/mcp/"
        )
        location = started.headers["location"]
    assert server["issuer"] == "https://syna.example"
    assert resource == resource | {
        "resource": "https://syna.example/mcp",
        "authorization_servers": ["https://syna.example"],
    }
    assert location.startswith("https://syna.example/oauth/consent?request=")
    request_id = query(location)["request"]
    approved = await approve(world.editor, request_id)
    assert query(approved.json()["redirect_to"])["iss"] == server["issuer"]
    denied_id = request_of_location(
        await _authorize_at(client["client_id"], "https://syna.example/mcp")
    )
    denied = await world.editor.client.post(f"/oauth/requests/{denied_id}/deny")
    assert query(denied.json()["redirect_to"])["iss"] == server["issuer"]


async def _authorize_at(client_id: str, resource: str) -> httpx2.Response:
    async with http_client() as http:
        return await authorize(http, client_id, pkce()[1], resource=resource)


def request_of_location(response: httpx2.Response) -> str:
    assert response.status_code == 302, response.text
    return query(response.headers["location"])["request"]


async def test_plain_http_away_from_this_machine_offers_no_oauth(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "http://syna.example")
    async with http_client() as http:
        for method, path in (
            ("GET", "/.well-known/oauth-authorization-server"),
            ("GET", "/.well-known/oauth-protected-resource/mcp"),
            ("POST", "/api/v1/oauth/register"),
            ("POST", "/api/v1/oauth/token"),
            ("GET", "/api/v1/oauth/authorize"),
        ):
            assert (await http.request(method, path)).status_code == 404, path
    refused = await post_mcp()
    assert refused.headers["www-authenticate"] == 'Bearer realm="syna"'


async def test_tokens_are_only_issued_for_the_mcp_server(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        elsewhere = await exchange(
            http, client["client_id"], code, verifier, resource="https://other.example/mcp"
        )
        assert (elsewhere.status_code, elsewhere.json()["error"]) == (400, "invalid_target")
        # Refused before the code was used: it still works for the right resource.
        tokens = await exchange(http, client["client_id"], code, verifier)
        assert tokens.status_code == 200, tokens.text
    listed = (await world.editor.client.get("/auth/tokens")).json()
    grant = Grant(
        client["client_id"],
        tokens.json()["access_token"],
        tokens.json()["refresh_token"],
        listed[0]["id"],
    )
    wrong = await refresh(grant, resource="https://other.example/mcp")
    assert (wrong.status_code, wrong.json()["error"]) == (400, "invalid_target")
    assert (await refresh(grant, resource="http://localhost:5180/mcp")).status_code == 200


async def test_a_grant_stops_when_the_address_of_the_server_changes(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = await oauth_flow(world.editor)
    monkeypatch.setattr(get_settings(), "public_base_url", "http://127.0.0.1:5180")
    assert (await post_mcp(grant.access)).status_code == 401
    assert (await refresh(grant)).json()["error"] == "invalid_target"


@pytest.mark.parametrize("accepting", [False, True])
async def test_a_token_is_asked_for_the_resource_it_was_approved_for(
    api: Api, world: World, accepting: bool
) -> None:
    """The other resource of Syna, the one of links, is as wrong as anyone else's."""
    await world.owner.client.patch("/instance/settings", json={"accept_links": accepting})
    other = "http://localhost:5180/api/v1"
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        wrong = await exchange(http, client["client_id"], code, verifier, resource=other)
        assert (wrong.status_code, wrong.json()["error"]) == (400, "invalid_target")
        # Refused before the code was used.
        assert (await exchange(http, client["client_id"], code, verifier)).status_code == 200
    grant = await oauth_flow(world.editor)
    wrong = await refresh(grant, resource=other)
    assert (wrong.status_code, wrong.json()["error"]) == (400, "invalid_target")
    assert (await refresh(grant)).status_code == 200


async def test_the_one_scope_granted_is_mcp(api: Api, world: World, db: AsyncSession) -> None:
    async with http_client() as http:
        client = await register(http, scope="claudeai")
        verifier, challenge = pkce()
        started = await authorize(
            http, client["client_id"], challenge, scope="claudeai offline_access"
        )
        code = await approved_code(world.editor, request_of(started))
        tokens = (await exchange(http, client["client_id"], code, verifier)).json()
    assert tokens["scope"] == "mcp"
    assert list(await db.scalars(select(OAuthGrant.scopes))) == [["mcp"]]
    listed = (await world.editor.client.get("/auth/tokens")).json()
    grant = Grant(
        client["client_id"], tokens["access_token"], tokens["refresh_token"], listed[0]["id"]
    )
    assert (await refresh(grant, scope="claudeai")).json()["error"] == "invalid_scope"
    assert (await refresh(grant, scope="mcp")).status_code == 200


async def test_any_spent_refresh_token_is_recognised_after_several_rotations(
    api: Api, world: World
) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    third = await refreshed(second)
    # Still within the grace of its own rotation: refused, the grant lives on.
    assert (await refresh(first)).json()["error"] == "invalid_grant"
    assert (await post_mcp(third.access)).status_code == 200

    await rotated_ago(first, 61)
    fourth = await refreshed(third)
    assert (await refresh(first)).json()["error"] == "invalid_grant"
    assert (await world.editor.client.get("/auth/tokens")).json() == []
    assert (await post_mcp(fourth.access)).status_code == 401
    assert (await refresh(fourth)).json()["error"] == "invalid_grant"


async def test_a_spent_token_long_forgotten_still_revokes_the_grant(
    api: Api, world: World, db: AsyncSession
) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    await rotated_ago(first, 61)
    third = await refreshed(second)
    # The rows of old replacements are gone: the family still recognises them.
    assert (
        await db.scalar(
            select(func.count()).where(
                OAuthSpentRefreshToken.token_hash == hash_token(first.refresh)
            )
        )
        == 0
    )
    assert (await refresh(first)).json()["error"] == "invalid_grant"
    assert (await post_mcp(third.access)).status_code == 401


async def test_another_client_replaying_a_spent_token_changes_nothing(
    api: Api, world: World
) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    await rotated_ago(first, 61)
    other = await oauth_flow(world.editor)
    foreign = Grant(other.client_id, other.access, first.refresh, other.token_id)
    assert (await refresh(foreign)).json()["error"] == "invalid_grant"
    assert (await post_mcp(second.access)).status_code == 200
    assert (await refreshed(second)).access


async def test_a_code_exchanged_twice_revokes_what_it_gave(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        first = await exchange(http, client["client_id"], code, verifier)
        assert first.status_code == 200
        second = await exchange(http, client["client_id"], code, verifier)
        assert (second.status_code, second.json()["error"]) == (400, "invalid_grant")
        third = await exchange(http, client["client_id"], code, verifier)
        assert third.json()["error"] == "invalid_grant"
    assert (await post_mcp(first.json()["access_token"])).status_code == 401
    assert (await world.editor.client.get("/auth/tokens")).json() == []


async def test_a_code_exchanged_twice_at_once_leaves_no_grant(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        answers = await asyncio.gather(
            exchange(http, client["client_id"], code, verifier),
            exchange(http, client["client_id"], code, verifier),
        )
    assert sorted(answer.status_code for answer in answers) == [200, 400]
    [issued] = [answer.json() for answer in answers if answer.status_code == 200]
    assert (await post_mcp(issued["access_token"])).status_code == 401
    assert (await world.editor.client.get("/auth/tokens")).json() == []


async def test_a_code_replayed_by_another_client_changes_nothing(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        first = await exchange(http, client["client_id"], code, verifier)
        other = await register(http)
        assert (await exchange(http, other["client_id"], code, verifier)).json()[
            "error"
        ] == "invalid_grant"
        wrong = await exchange(http, client["client_id"], code, pkce()[0])
        assert wrong.json()["error"] == "invalid_grant"
    assert (await post_mcp(first.json()["access_token"])).status_code == 200


# --- Bounds -------------------------------------------------------------------


def authorize_error(response: httpx2.Response) -> str:
    """The error an authorization request was refused with, wherever it is reported."""
    if response.status_code == 302:
        return query(response.headers["location"])["error"]
    return response.json()["error"]


async def test_pending_requests_are_limited_per_client_and_address(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth_provider, "PENDING_PER_CLIENT", 2)
    monkeypatch.setattr(oauth_provider, "PENDING_PER_ADDRESS", 3)
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        first = request_of(await authorize(http, client["client_id"], challenge))
        request_of(await authorize(http, client["client_id"], challenge))
        full = await authorize(http, client["client_id"], challenge)
        assert authorize_error(full) == "temporarily_unavailable"
        # An answered request no longer waits.
        await approve(world.editor, first)
        request_of(await authorize(http, client["client_id"], challenge))

        other = await register(http)
        request_of(await authorize(http, other["client_id"], challenge))
        crowded = await authorize(http, other["client_id"], challenge)
        assert authorize_error(crowded) == "temporarily_unavailable"


async def test_what_a_client_sends_is_bounded(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        long_state = await authorize(http, client["client_id"], challenge, state="s" * 1025)
        assert authorize_error(long_state) == "invalid_request"
        for fields in (
            {"redirect_uris": [f"https://client.example/{n}" for n in range(11)]},
            {"redirect_uris": [f"https://client.example/{'x' * 2001}"]},
            {"client_name": "x" * 20_000},
        ):
            response = await http.post(
                "/api/v1/oauth/register", json={"redirect_uris": [REDIRECT], **fields}
            )
            assert response.status_code == 400, fields
            assert response.json()["error"] == "invalid_client_metadata"


# --- Migrations ---------------------------------------------------------------

OAUTH_REVISIONS = ["49e3deab859d", "9815529174d1", "ceeb285177b7", "88bc2982d9a8"]


async def test_downgrading_oauth_removes_its_tokens_and_keeps_the_others(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, created = await api.token(world.editor, name="Script")
    await oauth_flow(world.editor)
    try:
        for revision in reversed(OAUTH_REVISIONS):
            await run_migration(revision, downgrade=True)
        names = list(await db.scalars(select(PersonalAccessToken.name)))
        await db.commit()
        assert names == ["Script"]
    finally:
        for revision in OAUTH_REVISIONS:
            await run_migration(revision)
    assert (
        await api.client(headers={"Authorization": f"Bearer {created['token']}"}).get("/auth/me")
    ).status_code == 200


# --- Calls in flight ------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_pages", {}),
        ("create_note", {"text": "Late note"}),
    ],
)
async def test_a_call_ends_with_the_access_token_it_was_admitted_with(
    api: Api,
    world: World,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict,
) -> None:
    """A refresh waits for the calls holding the token; its expiry by the clock does not."""
    grant = await oauth_flow(world.editor)
    spec = mcp_tools.TOOLS[tool]

    async def then_gone(call, args):
        outcome = await spec.handler(call, args)
        await expire_access(uuid.UUID(grant.token_id))
        return outcome

    monkeypatch.setitem(mcp_tools.TOOLS, tool, dataclasses.replace(spec, handler=then_gone))
    async with connect(grant.access) as client:
        await client.list_tools()
        late = await call(client, tool, project_id=world.general, **arguments)
    assert late.error["code"] == "auth.token_revoked"
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 0
    # The grant itself lives on, for work it scheduled and for its next refresh.
    assert await principal_of_token(db, uuid.UUID(grant.token_id)) is not None


# --- Client authentication --------------------------------------------------------


def basic(client_id: str, secret: str) -> dict[str, str]:
    pair = f"{quote(client_id, safe='')}:{quote(secret, safe='')}".encode()
    return {"Authorization": f"Basic {base64.b64encode(pair).decode()}"}


async def test_a_client_authenticates_with_http_basic_alone(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http, token_endpoint_auth_method="client_secret_basic")
        credentials = basic(client["client_id"], client["client_secret"])
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        }
        wrong = await http.post(
            "/api/v1/oauth/token", data=form, headers=basic(client["client_id"], "nope")
        )
        assert (wrong.status_code, wrong.json()["error"]) == (401, "invalid_client")
        issued = await http.post("/api/v1/oauth/token", data=form, headers=credentials)
        assert issued.status_code == 200, issued.text
        renewed = await http.post(
            "/api/v1/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": issued.json()["refresh_token"]},
            headers=credentials,
        )
        assert renewed.status_code == 200, renewed.text
        preflight = await http.options(
            "/api/v1/oauth/token",
            headers={
                "Origin": "https://client.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization",
            },
        )
    assert preflight.status_code == 200
    assert "authorization" in preflight.headers["access-control-allow-headers"].lower()


async def test_the_redirect_uri_may_be_left_out_of_the_exchange(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http, redirect_uris=[REDIRECT, "https://client.example/other"])
        for sent, expected in ((None, 200), (REDIRECT, 200), ("https://client.example/other", 400)):
            verifier, challenge = pkce()
            code = await approved_code(
                world.editor, request_of(await authorize(http, client["client_id"], challenge))
            )
            form = {
                "grant_type": "authorization_code",
                "client_id": client["client_id"],
                "code": code,
                "code_verifier": verifier,
            }
            if sent is not None:
                form["redirect_uri"] = sent
            response = await http.post("/api/v1/oauth/token", data=form)
            assert response.status_code == expected, (sent, response.text)


async def test_pkce_values_must_be_well_formed(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        _, valid = pkce()
        # Same length and alphabet, but its last character sets bits no 32-byte digest has.
        last = BASE64URL.index(valid[-1])
        stray_bits = valid[:-1] + BASE64URL[last | 1]
        for challenge in ("short", "x" * 200, "!" * 43, stray_bits):
            refused = await authorize(http, client["client_id"], challenge)
            assert authorize_error(refused) == "invalid_request", challenge
        short = "a" * 42
        digest = hashlib.sha256(short.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        undersized = await exchange(http, client["client_id"], code, short)
        assert (undersized.status_code, undersized.json()["error"]) == (400, "invalid_request")


async def test_answers_carrying_secrets_are_never_stored(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http, token_endpoint_auth_method="client_secret_post")
        registered = await http.post(
            "/api/v1/oauth/register",
            json={"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "client_secret_post"},
        )
        _, challenge = pkce()
        approved_id = request_of(await authorize(http, client["client_id"], challenge))
        denied_id = request_of(await authorize(http, client["client_id"], challenge))
    approved = await approve(world.editor, approved_id)
    denied = await world.editor.client.post(f"/oauth/requests/{denied_id}/deny")
    for response in (registered, approved, denied):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"


# --- What the consent page says ---------------------------------------------------

REVIEW = Path(__file__).resolve().parents[2] / "frontend/src/features/oauth/review.json"
NOT_A_TOOL = {"beyondYou", "share"}


def _review_keys(names: set[str], conversation_names: set[str]) -> set[str]:
    """What the consent page must say a grant can do, from the tools it gets."""
    keys = set()
    for name in names:
        spec = mcp_tools.TOOLS[name]
        if name in conversation_names:
            keys.add("postConversations" if spec.writes else "readConversations")
        elif spec.writes:
            keys.add("delete" if name.startswith(("trash_", "delete_")) else "write")
        else:
            keys.add(
                {"ask": "ask", "list_members": "members", "give_feedback": "feedback"}.get(
                    name, "read"
                )
            )
    return keys


@pytest.mark.parametrize("read_only", [True, False])
@pytest.mark.parametrize("conversations", [True, False])
def test_the_consent_review_says_exactly_what_the_tools_allow(
    read_only: bool, conversations: bool
) -> None:
    def tools(**choices) -> set[str]:
        principal = Principal(user_id=uuid.uuid4(), token_id=uuid.uuid4(), **choices)
        return {spec.name for spec in mcp_tools.available(principal)}

    conversation_names = tools(include_conversations=True) - tools()
    granted = tools(read_only=read_only, include_conversations=conversations)
    can = _review_keys(granted, conversation_names)
    cannot = set(NOT_A_TOOL)
    if not can & {"write", "delete"}:
        cannot.add("changeAnything")
    if "readConversations" not in can:
        cannot.add("conversations")
    elif "postConversations" not in can:
        cannot.add("postConversations")

    row = json.loads(REVIEW.read_text())[
        f"{'readOnly' if read_only else 'readWrite'}{'Conversations' if conversations else ''}"
    ]
    assert set(row["can"]) == can
    assert set(row["cannot"]) == cannot


async def test_an_international_host_gives_the_same_issuer_everywhere(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "https://Bücher.Example/")
    async with http_client() as http:
        server = (await http.get("/.well-known/oauth-authorization-server")).json()
        resource = (await http.get("/.well-known/oauth-protected-resource/mcp")).json()
        client = await register(http)
        approved_id = request_of_location(
            await authorize(http, client["client_id"], pkce()[1], resource=resource["resource"])
        )
        denied_id = request_of_location(
            await authorize(http, client["client_id"], pkce()[1], resource=resource["resource"])
        )
    assert server["issuer"] == "https://xn--bcher-kva.example"
    assert resource["resource"] == "https://xn--bcher-kva.example/mcp"
    approved = await approve(world.editor, approved_id)
    denied = await world.editor.client.post(f"/oauth/requests/{denied_id}/deny")
    for answer in (approved, denied):
        assert query(answer.json()["redirect_to"])["iss"] == server["issuer"]


@pytest.mark.parametrize(
    "resources",
    [
        [MCP_URL, "https://other.example/mcp"],
        ["https://other.example/mcp", MCP_URL],
        ["http://localhost:5180/mcp?tenant=1"],
        ["http://localhost:99999/mcp"],
        ["http://user@localhost:5180/mcp"],
        ["not a url"],
    ],
)
async def test_every_resource_indicator_must_be_the_mcp_server(
    api: Api, world: World, resources: list[str]
) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        params = [
            ("response_type", "code"),
            ("client_id", client["client_id"]),
            ("redirect_uri", REDIRECT),
            ("code_challenge", challenge),
            ("code_challenge_method", "S256"),
            *(("resource", value) for value in resources),
        ]
        started = await http.get("/api/v1/oauth/authorize", params=params)
        assert started.headers["location"].endswith("/oauth/error?error=invalid_target")

        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        form = [
            ("grant_type", "authorization_code"),
            ("client_id", client["client_id"]),
            ("code", code),
            ("code_verifier", verifier),
            ("redirect_uri", REDIRECT),
            *(("resource", value) for value in resources),
        ]
        refused = await http.post("/api/v1/oauth/token", content=urlencode(form), headers=FORM)
        assert (refused.status_code, refused.json()["error"]) == (400, "invalid_target")
        issued = await exchange(http, client["client_id"], code, verifier)
        renewal = [
            ("grant_type", "refresh_token"),
            ("client_id", client["client_id"]),
            ("refresh_token", issued.json()["refresh_token"]),
            *(("resource", value) for value in resources),
        ]
        refused = await http.post("/api/v1/oauth/token", content=urlencode(renewal), headers=FORM)
        assert refused.json()["error"] == "invalid_target"


async def test_a_single_callback_client_may_name_it_nowhere(api: Api, world: World) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        started = await authorize(http, client["client_id"], challenge, redirect_uri=None)
        code = await approved_code(world.editor, request_of(started))
        response = await http.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client["client_id"],
                "code": code,
                "code_verifier": verifier,
            },
        )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("scheme", ["basic", "BASIC"])
async def test_the_basic_scheme_is_read_in_any_case(api: Api, world: World, scheme: str) -> None:
    async with http_client() as http:
        client = await register(http, token_endpoint_auth_method="client_secret_basic")
        credentials = basic(client["client_id"], client["client_secret"])
        credentials["Authorization"] = credentials["Authorization"].replace("Basic", scheme, 1)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        issued = await http.post(
            "/api/v1/oauth/token",
            data={"grant_type": "authorization_code", "code": code, "code_verifier": verifier},
            headers=credentials,
        )
        assert issued.status_code == 200, issued.text
        renewed = await http.post(
            "/api/v1/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": issued.json()["refresh_token"]},
            headers=credentials,
        )
        assert renewed.status_code == 200, renewed.text


async def test_waiting_places_are_taken_one_at_a_time(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth_provider, "PENDING_PER_CLIENT", 1)
    async with http_client() as http:
        client = await register(http)
        _, challenge = pkce()
        answers = await asyncio.gather(
            *(authorize(http, client["client_id"], challenge) for _ in range(6))
        )
    consent = [a for a in answers if "/oauth/consent?" in a.headers["location"]]
    assert len(consent) == 1
    assert {authorize_error(a) for a in answers if a not in consent} == {"temporarily_unavailable"}


async def test_a_registration_is_measured_as_sent(api: Api, world: World) -> None:
    async with http_client() as http:
        padded = await http.post(
            "/api/v1/oauth/register",
            json={"redirect_uris": [REDIRECT], "unknown_field": "x" * 17_000},
        )
    assert (padded.status_code, padded.json()["error"]) == (400, "invalid_client_metadata")


async def test_a_call_ends_when_the_token_expires_during_its_final_checks(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The credential is read first in the final check, then the content: a token that
    expires meanwhile is caught right before the answer leaves."""
    from syna.mcp.authorization import Authorization

    grant = await oauth_flow(world.editor)
    changed = Authorization._content_changed

    async def expiring_meanwhile(self, session, rolled_back):
        await expire_access(uuid.UUID(grant.token_id))
        return await changed(self, session, rolled_back)

    monkeypatch.setattr(Authorization, "_content_changed", expiring_meanwhile)
    async with connect(grant.access) as client:
        await client.list_tools()
        late = await call(client, "list_pages", project_id=world.general)
    assert late.error["code"] == "auth.token_revoked"


async def test_the_consent_page_closes_with_oauth(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with http_client() as http:
        client = await register(http)
        request_id = request_of(await authorize(http, client["client_id"], pkce()[1]))
    monkeypatch.setattr(get_settings(), "public_base_url", "http://syna.example")
    body = {"workspace_id": None, "read_only": True, "include_conversations": False}
    for answer in (
        await world.editor.client.get(f"/oauth/requests/{request_id}"),
        await world.editor.client.post(f"/oauth/requests/{request_id}/approve", json=body),
        await world.editor.client.post(f"/oauth/requests/{request_id}/deny"),
    ):
        assert (answer.status_code, answer.json()["code"]) == (404, "oauth.unavailable")
    monkeypatch.setattr(get_settings(), "public_base_url", "http://localhost:5180")
    assert (await world.editor.client.get(f"/oauth/requests/{request_id}")).status_code == 200


async def test_a_damaged_or_made_up_refresh_token_revokes_nothing(api: Api, world: World) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    await rotated_ago(first, 61)

    def other_last(token: str) -> str:
        return token[:-1] + ("A" if token[-1] != "A" else "B")

    prefix = len("syna_ort_")
    for value in (
        other_last(second.refresh),
        other_last(first.refresh),
        second.refresh[: prefix + 22] + "0" * 8 + "x" * 44,
        "syna_ort_" + "x" * 74,
    ):
        damaged = Grant(second.client_id, second.access, value, second.token_id)
        assert (await refresh(damaged)).json()["error"] == "invalid_grant"
    assert (await post_mcp(second.access)).status_code == 200
    assert (await refreshed(second)).access


LATER_REVISIONS = ["88bc2982d9a8", "ceeb285177b7", "9815529174d1"]


async def test_migrating_oauth_down_and_up_keeps_connections(
    api: Api, world: World, db: AsyncSession
) -> None:
    first = await oauth_flow(world.editor)
    second = await refreshed(first)
    try:
        for revision in LATER_REVISIONS:
            await run_migration(revision, downgrade=True)
        kept = (
            await db.execute(text("SELECT refresh_hash, previous_refresh_hash FROM oauth_grants"))
        ).one()
        await db.commit()
        assert tuple(kept) == (hash_token(second.refresh), hash_token(first.refresh))
    finally:
        for revision in reversed(LATER_REVISIONS):
            await run_migration(revision)
    # Still connected, the token it replaced still recognised as a retry.
    assert (await post_mcp(second.access)).status_code == 200
    assert (await refresh(first)).json()["error"] == "invalid_grant"
    # Its next refresh starts a family, which recognises spent tokens from then on.
    third = await refreshed(second)
    fourth = await refreshed(third)
    await rotated_ago(third, 61)
    assert (await refresh(third)).json()["error"] == "invalid_grant"
    assert (await post_mcp(fourth.access)).status_code == 401


async def test_downgrading_forgets_codes_already_exchanged(
    api: Api, world: World, db: AsyncSession
) -> None:
    async with http_client() as http:
        client = await register(http)
        verifier, challenge = pkce()
        code = await approved_code(
            world.editor, request_of(await authorize(http, client["client_id"], challenge))
        )
        assert (await exchange(http, client["client_id"], code, verifier)).status_code == 200
    try:
        for revision in LATER_REVISIONS[:2]:
            await run_migration(revision, downgrade=True)
        left = await db.scalar(
            text("SELECT count(*) FROM oauth_authorizations WHERE code_hash = :code"),
            {"code": hash_token(code)},
        )
        await db.commit()
        assert left == 0
    finally:
        for revision in reversed(LATER_REVISIONS[:2]):
            await run_migration(revision)
