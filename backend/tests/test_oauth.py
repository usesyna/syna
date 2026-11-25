"""OAuth for the MCP server: metadata, registration, consent, tokens, refresh and revocation."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy import update
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

from syna import oauth
from syna.auth import service as auth_service
from syna.auth.principal import principal_of_token, principal_of_user
from syna.config import get_settings
from syna.db import SessionLocal
from syna.main import create_app
from syna.mcp.server import endpoint, rate_limit
from syna.oauth.models import OAuthClient, OAuthGrant
from syna.realtime.hub import CLOSE_UNAUTHENTICATED
from syna.security import OAUTH_REFRESH_PREFIX, hash_token, new_token

from .conftest import Actor, Api, Streams, World
from .mcp_support import BASE_URL, MCP_URL, connect, http_client, ok

ACCEPT = {"Accept": "application/json, text/event-stream"}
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
            name="Test client (client.example)",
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
        'http://localhost:5180/.well-known/oauth-protected-resource/mcp"'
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
