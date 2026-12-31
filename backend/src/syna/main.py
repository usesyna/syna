from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import Headers
from starlette.types import Receive, Scope, Send

from syna import errors, openapi
from syna.api import api_router
from syna.auth import token_usage
from syna.capture import mail as capture_mail
from syna.capture import service as capture_service
from syna.config import get_settings
from syna.cross_site import APP_ORIGINS, CrossSiteMiddleware
from syna.crypto import verify_secret_key
from syna.db import SessionLocal, engine
from syna.events import RequestContextMiddleware
from syna.extensions import load_extensions, registry
from syna.files import service as files_service
from syna.html_pages.document import FrameDocumentsMiddleware
from syna.instance.setup import announce_setup_token
from syna.limits import (
    AVATAR_MAX_BYTES,
    EMOJI_MAX_BYTES,
    GIF_MAX_BYTES,
    INCOMING_WEBHOOK_MAX_BYTES,
    MB,
    MULTIPART_ENVELOPE,
    BodySizeLimitMiddleware,
)
from syna.mcp import server as mcp_server
from syna.oauth import endpoints as oauth_endpoints

API_PREFIX = "/api/v1"


def _upload_limit() -> int:
    return get_settings().upload_max_mb * MB + MULTIPART_ENVELOPE


def _mcp_body_limit() -> int:
    """Allow one base64 file and its JSON-RPC envelope."""
    settings = get_settings()
    encoded_file = 4 * ((settings.upload_max_mb * MB + 2) // 3)
    return max(settings.request_max_mb * MB, encoded_file + 64 * 1024)


# Routes that take files or large documents, with the limit of their body in bytes;
# every other request gets SYNA_REQUEST_MAX_MB.
BODY_LIMITS = (
    (mcp_server.PATH, _mcp_body_limit),
    (rf"{API_PREFIX}/projects/[^/]+/attachments", _upload_limit),
    (rf"{API_PREFIX}/mcp/uploads/[^/]+", _upload_limit),
    (rf"{API_PREFIX}/conversations/[^/]+/attachments", _upload_limit),
    (rf"{API_PREFIX}/whiteboards/[^/]+/images", _upload_limit),
    (rf"{API_PREFIX}/pages/[^/]+/cover", _upload_limit),
    (rf"{API_PREFIX}/workspaces/[^/]+/emoji", lambda: EMOJI_MAX_BYTES + MULTIPART_ENVELOPE),
    (rf"{API_PREFIX}/workspaces/[^/]+/gifs", lambda: GIF_MAX_BYTES + MULTIPART_ENVELOPE),
    (rf"{API_PREFIX}/auth/me/avatar", lambda: AVATAR_MAX_BYTES + MULTIPART_ENVELOPE),
    (rf"{API_PREFIX}/hooks/channels/[^/]+", lambda: INCOMING_WEBHOOK_MAX_BYTES),
    (
        rf"{API_PREFIX}/projects/[^/]+/files",
        lambda: files_service.MAX_FILES_PER_UPLOAD * get_settings().upload_max_mb * MB + 256 * 1024,
    ),
    (
        rf"{API_PREFIX}/(projects/[^/]+/imports|workspaces/[^/]+/slack-imports)",
        lambda: get_settings().import_max_mb * MB + MULTIPART_ENVELOPE,
    ),
    (
        rf"{API_PREFIX}/workspaces/[^/]+/atlassian-imports",
        lambda: get_settings().atlassian_import_max_mb * MB + MULTIPART_ENVELOPE,
    ),
    (
        rf"{API_PREFIX}/whiteboards/[^/]+/scene",
        lambda: max(get_settings().realtime_max_document_bytes, get_settings().request_max_mb * MB),
    ),
    # A raw mail posted by a provider, with its files (``syna.capture.inbound``).
    (rf"{API_PREFIX}/capture/mail/(inbound|resend)", lambda: capture_mail.MAX_MAIL_BYTES),
    (
        rf"{API_PREFIX}/capture/files",
        lambda: capture_service.total_limit_mb() * MB + 256 * 1024,
    ),
    # The rest of quick capture takes a selection and a note, never a file: far below the
    # default.
    (rf"{API_PREFIX}/capture(/.*)?", lambda: capture_service.MAX_BODY_BYTES),
)


class AppCorsMiddleware(CORSMiddleware):
    """The CORS of the web application, except on the OAuth endpoints MCP clients call:
    they answer any origin themselves, without credentials."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in oauth_endpoints.OPEN_CORS_PATHS:
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


class DeviceCorsMiddleware(CORSMiddleware):
    """The CORS of the Syna app, for its origins alone and without credentials."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and Headers(scope=scope).get("origin") in APP_ORIGINS:
            await super().__call__(scope, receive, send)
            return
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        async with SessionLocal() as session:
            await verify_secret_key(session)
            await session.commit()
            await announce_setup_token(session)
    except (SQLAlchemyError, OSError) as exc:
        raise RuntimeError(
            "Cannot use the database: check that it is running, that SYNA_DATABASE_URL is "
            "right and that migrations are applied (`make migrate`)."
        ) from exc
    try:
        async with token_usage.running(), mcp_server.endpoint.running():
            yield
    finally:
        await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Syna",
        version=version("syna"),
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        # Operation ids are the handler names: stable and readable in generated clients.
        generate_unique_id_function=lambda route: route.name,
    )
    app.add_middleware(RequestContextMiddleware)
    origins = get_settings().cors_origins
    if origins:
        app.add_middleware(
            AppCorsMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.add_middleware(
        DeviceCorsMiddleware,
        allow_origins=APP_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "ETag", "Retry-After", "Syna-Realtime-Cursor"],
    )
    errors.install(app)
    app.add_middleware(
        CrossSiteMiddleware,
        exempt_prefixes=(
            f"{API_PREFIX}/public/",
            f"{API_PREFIX}/hooks/",
            *oauth_endpoints.NO_SESSION_PATHS,
        ),
    )
    # The body limit runs before middleware that may read the request body.
    app.add_middleware(BodySizeLimitMiddleware, route_limits=BODY_LIMITS)
    app.add_middleware(FrameDocumentsMiddleware, prefix=API_PREFIX)
    app.include_router(api_router, prefix=API_PREFIX)
    # The MCP server, outside the versioned API: agents connect to <public URL>/mcp.
    app.add_route(
        mcp_server.PATH,
        mcp_server.endpoint,
        methods=["GET", "POST", "DELETE"],
        include_in_schema=False,
    )
    # How MCP clients get a token for it (OAuth): metadata, registration and tokens.
    for path, endpoint, methods in oauth_endpoints.ROUTES:
        app.add_route(path, endpoint, methods=methods, include_in_schema=False)
    load_extensions()
    for router in registry.routers:
        app.include_router(router, prefix=API_PREFIX)
    app.openapi = lambda: openapi.openapi(app)  # type: ignore[method-assign]
    return app


app = create_app()
