"""The OAuth endpoints MCP clients call, served by the SDK's handlers outside the versioned API.

Every URL comes from ``SYNA_PUBLIC_BASE_URL`` (``syna.oauth.issuer``); on an instance
that is neither on https nor on this machine, none of them exists. What a client calls
from a browser (the metadata, registration and token endpoints) answers any origin,
without credentials; the authorization endpoint is a page the browser is sent to.
"""

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.routes import cors_middleware
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import request_response
from starlette.types import ASGIApp, Receive, Scope, Send

from syna.mcp.server import PATH as MCP_PATH
from syna.mcp.server import mcp_url
from syna.oauth import SCOPE, available, canonical_url, issuer
from syna.oauth.provider import provider
from syna.ratelimit import RateLimiter

PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE_PATH = "/api/v1/oauth/authorize"
TOKEN_PATH = "/api/v1/oauth/token"
REGISTER_PATH = "/api/v1/oauth/register"
# Registrations an address may make; MCP clients hosted by a service share a few.
registrations = RateLimiter(limit=30, window=600.0)


def resource_metadata_url() -> str:
    """Where the MCP server describes how to get a token for it (RFC 9728)."""
    return f"{issuer()}{PROTECTED_RESOURCE_PATH}{MCP_PATH}"


async def protected_resource(request: Request) -> Response:
    metadata = ProtectedResourceMetadata.model_validate(
        {
            "resource": mcp_url(),
            "authorization_servers": [issuer()],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [SCOPE],
            "resource_name": "Syna",
        }
    )
    return await ProtectedResourceMetadataHandler(metadata).handle(request)


async def authorization_server(request: Request) -> Response:
    base = issuer()
    metadata = OAuthMetadata.model_validate(
        {
            "issuer": base,
            "authorization_endpoint": f"{base}{AUTHORIZE_PATH}",
            "token_endpoint": f"{base}{TOKEN_PATH}",
            "registration_endpoint": f"{base}{REGISTER_PATH}",
            "scopes_supported": [SCOPE],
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
    )
    return await MetadataHandler(metadata).handle(request)


_registration = RegistrationHandler(
    provider,
    # Any scope is accepted and none limits anything (``RegisteredClient``).
    options=ClientRegistrationOptions(enabled=True, default_scopes=[SCOPE]),
)


async def register(request: Request) -> Response:
    wait = registrations.hit(request.client.host if request.client else "unknown")
    if wait is not None:
        return JSONResponse(
            {"error": "too_many_requests", "error_description": "Too many registrations"},
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    return await _registration.handle(request)


def _token_error(error: str, description: str) -> Response:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=400,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


_tokens = TokenHandler(provider, ClientAuthenticator(provider))


async def token(request: Request) -> Response:
    """The SDK's token endpoint, after the checks it leaves to the server."""
    form = await request.form()
    resource = form.get("resource")
    # RFC 8707: a token is only ever issued for the MCP server of Syna.
    if isinstance(resource, str) and canonical_url(resource) != mcp_url():
        return _token_error("invalid_target", "The resource must be the MCP server of Syna")
    return await _tokens.handle(request)


class _WhenAvailable:
    """An endpoint that exists only while the instance can offer OAuth safely."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not available():
            response = JSONResponse(
                {
                    "error": "temporarily_unavailable",
                    "error_description": "OAuth needs SYNA_PUBLIC_BASE_URL on https",
                },
                status_code=404,
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _metadata(handler) -> ASGIApp:
    return _WhenAvailable(cors_middleware(handler, ["GET", "OPTIONS"]))


def _client_call(handler) -> ASGIApp:
    return _WhenAvailable(cors_middleware(handler, ["POST", "OPTIONS"]))


# (path, ASGI application, methods), mounted by ``syna.main``.
ROUTES: list[tuple[str, ASGIApp, list[str]]] = [
    (f"{PROTECTED_RESOURCE_PATH}{MCP_PATH}", _metadata(protected_resource), ["GET", "OPTIONS"]),
    (PROTECTED_RESOURCE_PATH, _metadata(protected_resource), ["GET", "OPTIONS"]),
    (AUTHORIZATION_SERVER_PATH, _metadata(authorization_server), ["GET", "OPTIONS"]),
    (REGISTER_PATH, _client_call(register), ["POST", "OPTIONS"]),
    (TOKEN_PATH, _client_call(token), ["POST", "OPTIONS"]),
    # A page the browser is sent to: no CORS.
    (
        AUTHORIZE_PATH,
        _WhenAvailable(request_response(AuthorizationHandler(provider).handle)),
        ["GET", "POST"],
    ),
]
# They answer any origin themselves: the CORS of the web application leaves them alone.
OPEN_CORS_PATHS = frozenset(path for path, _, _ in ROUTES if path != AUTHORIZE_PATH)
# They take no cookie: the rule against cross-site writes with the session has no object.
NO_SESSION_PATHS = (REGISTER_PATH, TOKEN_PATH)
