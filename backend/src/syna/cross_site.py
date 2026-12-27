"""Writes a browser sends with the session cookie on behalf of another origin.

The session cookie is ``SameSite=Lax``, so a browser does not attach it to a
write started by another *site*, and the JSON endpoints refuse the bodies a form
can send. Neither covers another origin of the same site (a sibling subdomain,
another port of the same host): its forms and ``fetch`` calls without CORS
carry the cookie to every endpoint, also those that take no body or a file.

:class:`CrossSiteMiddleware` refuses (403 ``auth.cross_site_request``) a
``POST``, ``PUT``, ``PATCH`` or ``DELETE`` that carries the session cookie when
the browser says where it comes from and that is not here: an ``Origin`` other
than the web application (``SYNA_PUBLIC_BASE_URL``), a configured CORS origin or
the API's own host; without ``Origin``, a ``Sec-Fetch-Site`` other than
``same-origin`` or ``none``. Not concerned: requests with neither header (not
from a browser), requests with a bearer token (a browser never adds one on its
own, and the token then takes precedence over the cookie), the public pages and
the webhooks. WebSockets check their origin themselves. Cookie requests from opaque origins
and cross-site subresource reads also cannot use the session.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from syna.auth.principal import SESSION_COOKIE
from syna.config import get_settings

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Where the pages of the Syna app come from, on Apple devices and on Android. Apart from
# SYNA_CORS_ORIGINS, which also opens the session cookie, passkeys and sockets: these may only
# send a token (``syna.auth.app_access``), never a cookie.
APP_ORIGINS = ("capacitor://localhost", "https://localhost")
_SAME_ORIGIN = frozenset({"same-origin", "none"})


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def origin_allowed(origin: str, host: str | None) -> bool:
    """Whether an ``Origin`` is the web application, a CORS origin or the API's host."""
    settings = get_settings()
    allowed = {_origin_of(settings.public_base_url), *map(_origin_of, settings.cors_origins)}
    return origin.lower() in allowed or (host is not None and urlsplit(origin).netloc == host)


class CrossSiteMiddleware:
    def __init__(self, app: ASGIApp, *, exempt_prefixes: Iterable[str]) -> None:
        self.app = app
        self.exempt_prefixes = tuple(exempt_prefixes)

    def _refused(self, scope: Scope) -> bool:
        if scope["path"].startswith(self.exempt_prefixes):
            return False
        request = HTTPConnection(scope)
        if SESSION_COOKIE not in request.cookies:
            return False
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            return False
        origin = request.headers.get("origin")
        fetch_site = request.headers.get("sec-fetch-site")
        if origin == "null":
            # Sandboxed documents have an opaque origin, even on Syna's host.
            return True
        if scope["method"] in SAFE_METHODS:
            # Some resource requests from an opaque origin omit Origin.
            return (
                origin is None
                and fetch_site == "cross-site"
                and request.headers.get("sec-fetch-mode") != "navigate"
            )
        if origin is not None:
            return not origin_allowed(origin, request.headers.get("host"))
        return fetch_site is not None and fetch_site.lower() not in _SAME_ORIGIN

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self._refused(scope):
            response = JSONResponse(
                {
                    "detail": "This request comes from another site",
                    "code": "auth.cross_site_request",
                    "params": {},
                },
                status_code=403,
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
