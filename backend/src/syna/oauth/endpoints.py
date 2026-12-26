"""The OAuth endpoints MCP clients call, served by the SDK's handlers outside the versioned API.

Every URL comes from ``SYNA_PUBLIC_BASE_URL`` (``syna.oauth.issuer``); on an instance
that is neither on https nor on this machine, none of them exists. What a client calls
from a browser (the metadata, registration and token endpoints) answers any origin,
without credentials; the authorization endpoint is a page the browser is sent to.
"""

import base64
import binascii
import contextlib
import json
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.routes import cors_middleware
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from starlette.datastructures import FormData, QueryParams
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import request_response
from starlette.types import ASGIApp, Receive, Scope, Send

from syna.mcp.server import PATH as MCP_PATH
from syna.mcp.server import mcp_url
from syna.oauth import (
    REGISTRATION_MAX_BYTES,
    SCOPE,
    available,
    canonical_url,
    issuer,
    link_resource,
)
from syna.oauth.provider import CODE_VERIFIER, provider
from syna.ratelimit import RateLimiter

PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE_PATH = "/api/v1/oauth/authorize"
TOKEN_PATH = "/api/v1/oauth/token"
REGISTER_PATH = "/api/v1/oauth/register"
REVOKE_PATH = "/api/v1/oauth/revoke"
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
    )
    return await MetadataHandler(metadata).handle(request)


_registration = RegistrationHandler(
    provider,
    # Any scope is accepted and none limits anything (``RegisteredClient``).
    options=ClientRegistrationOptions(enabled=True, default_scopes=[SCOPE]),
)


async def register(request: Request) -> Response:
    wait = registrations.hit(request.client.host if request.client else "unknown")
    # Measured as sent, before anything parses it or drops what it does not know.
    if wait is None and len(await request.body()) > REGISTRATION_MAX_BYTES:
        return JSONResponse(
            {
                "error": "invalid_client_metadata",
                "error_description": "The registration is too large",
            },
            status_code=400,
        )
    if wait is not None:
        return JSONResponse(
            {"error": "too_many_requests", "error_description": "Too many registrations"},
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    response = await _registration.handle(request)
    # It may carry the client's secret.
    response.headers.update(NO_STORE)
    return response


NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _token_error(error: str, description: str) -> Response:
    return JSONResponse(
        {"error": error, "error_description": description}, status_code=400, headers=NO_STORE
    )


_tokens = TokenHandler(provider, ClientAuthenticator(provider))


def _foreign_resource(params: FormData | QueryParams) -> bool:
    """RFC 8707: a token is only ever issued for the MCP server of Syna, or for its REST API
    to another Syna server. A request names one of them at most, always the same (the provider
    holds it to the scope asked for); one Syna cannot read is refused too."""
    named = {
        canonical_url(value) if isinstance(value, str) else None
        for value in params.getlist("resource")
    }
    return len(named) > 1 or not named <= {mcp_url(), link_resource()}


def _basic_client_id(request: Request) -> str | None:
    """The client id of HTTP Basic client authentication (RFC 6749 2.3.1), if any."""
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(credentials, validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    client_id, colon, _ = decoded.partition(":")
    return unquote(client_id) if colon else None


def _with_form(request: Request, items: list[tuple[str, str]]) -> Request:
    """The same request, with this form as its body."""
    body = urlencode(items).encode()

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    headers = [
        (name, value)
        for name, value in request.scope["headers"]
        if name not in (b"content-type", b"content-length", b"authorization")
    ]
    headers += [
        (b"content-type", b"application/x-www-form-urlencoded"),
        (b"content-length", str(len(body)).encode()),
    ]
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    if scheme:
        # The scheme is case-insensitive (RFC 7235); the handler only reads "Basic".
        name = "Basic" if scheme.lower() == "basic" else scheme
        headers.append((b"authorization", f"{name} {credentials.strip()}".encode("latin-1")))
    return Request({**request.scope, "headers": headers}, receive)


async def token(request: Request) -> Response:
    """The SDK's token endpoint, after the checks it leaves to the server."""
    form = await request.form()
    items = [(key, value) for key, value in form.multi_items() if isinstance(value, str)]
    if _foreign_resource(form):
        return _token_error("invalid_target", "The resource is not one of this Syna")
    if (named := form.get("resource")) is not None:
        # Each of the two resources is right only for what was approved for it.
        meant = await provider.resource_meant(form.get("code"), form.get("refresh_token"))
        if meant is not None and canonical_url(str(named)) != meant:
            return _token_error("invalid_target", "The approval was for another resource")
    verifier = form.get("code_verifier")
    if form.get("grant_type") == "authorization_code" and not (
        isinstance(verifier, str) and CODE_VERIFIER.fullmatch(verifier)
    ):
        return _token_error("invalid_request", "The code verifier is not a PKCE verifier")
    changed = False
    # OAuth 2.1 leaves the redirect URI out of the exchange: the handler, written for 2.0,
    # compares it with the one of the request, so it gets that one.
    code = form.get("code")
    if (
        form.get("grant_type") == "authorization_code"
        and "redirect_uri" not in form
        and isinstance(code, str)
        and (redirect_uri := await provider.redirect_uri_of(code)) is not None
    ):
        items.append(("redirect_uri", redirect_uri))
        changed = True
    # A confidential client may authenticate with the Authorization header alone; the
    # handler reads its id from the form.
    basic_client_id = _basic_client_id(request)
    if "client_id" not in form and basic_client_id is not None:
        items.append(("client_id", basic_client_id))
        changed = True
    if basic_client_id is not None and not request.headers["authorization"].startswith("Basic "):
        changed = True
    return await _tokens.handle(_with_form(request, items) if changed else request)


async def revoke(request: Request) -> Response:
    """RFC 7009: a client gives back its grant. A token Syna does not know is no error."""
    try:
        client = await _tokens.client_authenticator.authenticate_request(request)
    except AuthenticationError:
        return JSONResponse({"error": "invalid_client"}, status_code=401, headers=NO_STORE)
    value = (await request.form()).get("token")
    if not isinstance(value, str) or not value:
        return _token_error("invalid_request", "The token is missing")
    await provider.revoke(client, value)
    return Response(status_code=200, headers=NO_STORE)


_authorization = AuthorizationHandler(provider)


async def authorize(request: Request) -> Response:
    """The SDK's authorization endpoint; only the consent page is reached from it.

    Anyone can register a client: before the person has chosen to answer it, Syna never
    sends the browser to its callback. A refused request is told on a page of Syna.
    """
    params = request.query_params if request.method == "GET" else await request.form()
    if _foreign_resource(params):
        return _refused("invalid_target")
    response = await _authorization.handle(request)
    location = response.headers.get("location", "")
    if response.status_code == 302 and location.startswith(f"{issuer()}/oauth/consent?"):
        return response
    error = "invalid_request"
    if response.status_code == 302:
        error = parse_qs(urlsplit(location).query).get("error", [error])[0]
    else:
        with contextlib.suppress(ValueError, AttributeError):
            error = json.loads(bytes(response.body))["error"]
    return _refused(error)


def _refused(error: str) -> Response:
    """A refused request, told on a page of Syna."""
    return RedirectResponse(
        f"{issuer()}/oauth/error?{urlencode({'error': error})}", status_code=302, headers=NO_STORE
    )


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


def _token_call(handler) -> ASGIApp:
    """Like a client call, with the Authorization header of HTTP Basic client authentication."""
    return _WhenAvailable(
        CORSMiddleware(
            app=request_response(handler),
            allow_origins=["*"],
            allow_methods=["POST", "OPTIONS"],
            allow_headers=["Authorization", MCP_PROTOCOL_VERSION_HEADER],
        )
    )


# (path, ASGI application, methods), mounted by ``syna.main``.
ROUTES: list[tuple[str, ASGIApp, list[str]]] = [
    (f"{PROTECTED_RESOURCE_PATH}{MCP_PATH}", _metadata(protected_resource), ["GET", "OPTIONS"]),
    (PROTECTED_RESOURCE_PATH, _metadata(protected_resource), ["GET", "OPTIONS"]),
    (AUTHORIZATION_SERVER_PATH, _metadata(authorization_server), ["GET", "OPTIONS"]),
    (REGISTER_PATH, _client_call(register), ["POST", "OPTIONS"]),
    (TOKEN_PATH, _token_call(token), ["POST", "OPTIONS"]),
    (REVOKE_PATH, _token_call(revoke), ["POST", "OPTIONS"]),
    # A page the browser is sent to: no CORS.
    (
        AUTHORIZE_PATH,
        _WhenAvailable(request_response(authorize)),
        ["GET", "POST"],
    ),
]
# They answer any origin themselves: the CORS of the web application leaves them alone.
OPEN_CORS_PATHS = frozenset(path for path, _, _ in ROUTES if path != AUTHORIZE_PATH)
# They take no cookie: the rule against cross-site writes with the session has no object.
NO_SESSION_PATHS = (REGISTER_PATH, TOKEN_PATH, REVOKE_PATH)
