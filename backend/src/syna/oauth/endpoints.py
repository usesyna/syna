"""The OAuth endpoints MCP clients call, served by the SDK's handlers outside the versioned API.

Every URL comes from ``SYNA_PUBLIC_BASE_URL``. What a client calls from a browser
(the metadata, registration and token endpoints) answers any origin, without
credentials; the authorization endpoint is a page the browser is sent to.
"""

from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.routes import cors_middleware
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from syna.config import get_settings
from syna.mcp.server import PATH as MCP_PATH
from syna.mcp.server import mcp_url
from syna.oauth import SCOPE

PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"


def base_url() -> str:
    """The issuer: the public URL of the instance, without a trailing slash."""
    return get_settings().public_base_url.rstrip("/")


def resource_metadata_url() -> str:
    """Where the MCP server describes how to get a token for it (RFC 9728)."""
    return f"{base_url()}{PROTECTED_RESOURCE_PATH}{MCP_PATH}"


async def protected_resource(request: Request) -> Response:
    metadata = ProtectedResourceMetadata.model_validate(
        {
            "resource": mcp_url(),
            "authorization_servers": [base_url()],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [SCOPE],
            "resource_name": "Syna",
        }
    )
    return await ProtectedResourceMetadataHandler(metadata).handle(request)


async def authorization_server(request: Request) -> Response:
    base = base_url()
    metadata = OAuthMetadata.model_validate(
        {
            "issuer": base,
            "authorization_endpoint": f"{base}/api/v1/oauth/authorize",
            "token_endpoint": f"{base}/api/v1/oauth/token",
            "registration_endpoint": f"{base}/api/v1/oauth/register",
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


def _metadata(handler) -> ASGIApp:
    return cors_middleware(handler, ["GET", "OPTIONS"])


# (path, ASGI application, methods), mounted by ``syna.main``.
ROUTES: list[tuple[str, ASGIApp, list[str]]] = [
    (f"{PROTECTED_RESOURCE_PATH}{MCP_PATH}", _metadata(protected_resource), ["GET", "OPTIONS"]),
    (PROTECTED_RESOURCE_PATH, _metadata(protected_resource), ["GET", "OPTIONS"]),
    (AUTHORIZATION_SERVER_PATH, _metadata(authorization_server), ["GET", "OPTIONS"]),
]
# They answer any origin themselves: the CORS of the web application leaves them alone.
OPEN_CORS_PATHS = frozenset(path for path, _, _ in ROUTES)
