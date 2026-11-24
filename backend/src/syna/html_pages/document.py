"""Source encoding and browser isolation for HTML page documents."""

from pycrdt import Doc, Text
from starlette._utils import get_route_path
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.routing import compile_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from syna.errors import ErrorResponse

# Keep the source in a Yjs text separate from the BlockNote document. Page
# history can store the same bytes as any other page.
_SOURCE = "html"

PRIVATE_PATH = "/html-pages/{page_id}/document"
PUBLIC_PATH = "/public/sites/{slug}/html-pages/{item_id}/document"
SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms allow-downloads"
DOCUMENT_HEADERS = {
    "Content-Security-Policy": (
        f"sandbox {SANDBOX}; frame-ancestors 'self'; "
        "base-uri 'none'; object-src 'none'; frame-src 'none'; "
        "default-src http: https: data: blob:; "
        "script-src 'unsafe-inline' 'unsafe-eval' http: https: blob:; "
        "style-src 'unsafe-inline' http: https:; "
        "connect-src http: https: ws: wss:; form-action http: https:"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Robots-Tag": "noindex, nofollow",
}


def encode(source: str) -> bytes:
    doc = Doc()
    doc[_SOURCE] = Text(source)
    return doc.get_update()


def decode(state: bytes | None) -> str:
    if not state:
        return ""
    doc = Doc()
    doc.apply_update(state)
    return str(doc.get(_SOURCE, type=Text))


class FrameDocumentsMiddleware:
    """Check the fetch destination before authentication and sandbox every response."""

    def __init__(self, app: ASGIApp, *, prefix: str) -> None:
        self.app = app
        self.private = compile_path(prefix + PRIVATE_PATH)[0]
        self.public = compile_path(prefix + PUBLIC_PATH)[0]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = get_route_path(scope).removesuffix("/")
        public = self.public.fullmatch(path)
        if public is None and self.private.fullmatch(path) is None:
            await self.app(scope, receive, send)
            return
        destinations = Headers(scope=scope).getlist("sec-fetch-dest")
        if destinations and destinations not in (["iframe"], ["frame"]):
            error = ErrorResponse(
                code="site.not_found" if public else "html_page.not_found",
                detail="Site or page not found" if public else "HTML page not found",
                params={},
            )
            response = JSONResponse(
                error.model_dump(),
                status_code=404,
                headers={**DOCUMENT_HEADERS, "Vary": "Sec-Fetch-Dest"},
            )
            await response(scope, receive, send)
            return

        async def sandboxed_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(DOCUMENT_HEADERS)
                headers.add_vary_header("Sec-Fetch-Dest")
            await send(message)

        await self.app(scope, receive, sandboxed_send)
