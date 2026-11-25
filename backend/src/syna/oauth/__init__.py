"""OAuth 2.1 for the MCP server: MCP clients connect without a token pasted by hand.

Syna is the authorization server of its own MCP server (``/mcp``). A client
registers itself (RFC 7591, ``POST /api/v1/oauth/register``), sends the person
to ``GET /api/v1/oauth/authorize`` with PKCE (S256) and the address of the MCP
server as ``resource`` (RFC 8707), and the person approves on the consent page
of the web application (``/oauth/consent``) with their browser session, choosing
what they would choose for a personal access token: one workspace or all,
read-only or read-write, and the conversations option. The client exchanges the
code at ``POST /api/v1/oauth/token``.

A grant is an ordinary personal access token of the person who approved, named
after the client and the host it redirects to, plus an :class:`OAuthGrant` with
its refresh state: every limit, the revocation, the rate limit, the call counts
and the audit of tokens apply unchanged. Its access tokens (``syna_oat_``) are
accepted by the MCP server only, for :data:`ACCESS_TOKEN_LIFETIME`; its refresh
tokens (``syna_ort_``) rotate on every use, and the grant ends after
:data:`REFRESH_IDLE_LIFETIME` without one. Every refresh token of a grant shares a
family secret, so any spent one is recognised: it is refused, and past
:data:`REFRESH_REUSE_GRACE` after its own rotation the grant is revoked, as the
token was likely copied.

Metadata (RFC 9728 and RFC 8414) is served under ``/.well-known/`` and every URL
comes from ``SYNA_PUBLIC_BASE_URL``, never from the request, in one canonical form
(:func:`issuer`): clients compare the issuer and the resource exactly. OAuth is only
offered over https, or plain http to this machine (:func:`available`).

Events: ``token.create`` (with ``oauth``) and ``token.revoke`` of the token.
"""

from datetime import timedelta
from urllib.parse import urlsplit

from syna.config import get_settings

ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
# A grant without a refresh for this long ends; every refresh pushes it forward.
REFRESH_IDLE_LIFETIME = timedelta(days=30)
# How long a person has to approve or deny a request.
PENDING_REQUEST_LIFETIME = timedelta(minutes=10)
AUTHORIZATION_CODE_LIFETIME = timedelta(seconds=60)
# A client retrying a refresh it already made (a lost response) within this time is
# refused without ending the grant.
REFRESH_REUSE_GRACE = timedelta(seconds=60)
# Registered clients that never got a grant are forgotten after this long unused.
UNUSED_CLIENT_LIFETIME = timedelta(days=30)
SCOPE = "mcp"
# Requests waiting for an answer, per client and per address they came from.
PENDING_PER_CLIENT = 20
PENDING_PER_ADDRESS = 50
# Bounds of what a client sends.
STATE_MAX_LENGTH = 1024
REDIRECT_URIS_MAX = 10
REDIRECT_URI_MAX_LENGTH = 2000
REGISTRATION_MAX_BYTES = 16 * 1024
_DEFAULT_PORTS = {"http": 80, "https": 443}
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def canonical_url(url: str) -> str:
    """A URL as Syna compares it: scheme and host in lower case, no default port, no
    trailing slash, no query or fragment."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host if port in (None, _DEFAULT_PORTS.get(scheme)) else f"{host}:{port}"
    return f"{scheme}://{netloc}{parts.path.rstrip('/')}"


def issuer() -> str:
    """The issuer, in discovery and in every redirect: the canonical public URL."""
    return canonical_url(get_settings().public_base_url)


def available() -> bool:
    """OAuth carries credentials: only over https, or plain http to this machine."""
    parts = urlsplit(issuer())
    return parts.scheme == "https" or (
        parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS
    )
