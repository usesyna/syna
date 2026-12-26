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

Another Syna server connects the same way (``syna.linked``), for a different resource,
the REST API of this one (:func:`link_resource`), and with a scope of its own
(:data:`LINK_SCOPE`). The two never mix: a client that asks for one resource gets the
scope of that resource, its token opens nothing of the other, and a link is offered only
while the instance admin accepts links. A link ends when its person changes their password,
which no other grant does.

A client gives a grant back at ``POST /api/v1/oauth/revoke`` (RFC 7009).

Events: ``token.create`` (with ``oauth``, and ``linked`` for a link) and ``token.revoke``
of the token.
"""

from datetime import timedelta
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, ValidationError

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
# What another Syna server asks for, to let a person work here from there (``syna.linked``).
LINK_SCOPE = "linked"
# Where a Syna server takes a person back after they approved its link.
LINK_CALLBACK_PATH = "/api/v1/linked-servers/callback"
# Requests waiting for an answer, per client and per address they came from.
PENDING_PER_CLIENT = 20
PENDING_PER_ADDRESS = 50
# Bounds of what a client sends.
STATE_MAX_LENGTH = 1024
REDIRECT_URIS_MAX = 10
REDIRECT_URI_MAX_LENGTH = 2000
REGISTRATION_MAX_BYTES = 16 * 1024
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class _Url(BaseModel):
    # The form the SDK serialises the URLs of discovery in: an empty path stays empty.
    model_config = ConfigDict(url_preserve_empty_path=True)

    url: AnyHttpUrl


def canonical_url(url: str) -> str | None:
    """A URL as discovery serialises it, so that every comparison and every redirect agrees
    with it: scheme and host in lower case, an international host in its ASCII form, no
    default port, no trailing slash. None when it is not an http(s) URL with a host, or has
    credentials, a query or a fragment."""
    try:
        parsed = _Url(url=url.strip()).url
    except ValidationError:
        return None
    if parsed.username or parsed.password or parsed.query is not None or parsed.fragment:
        return None
    return str(parsed).rstrip("/")


def issuer() -> str:
    """The issuer, in discovery and in every redirect: the canonical public URL."""
    public = get_settings().public_base_url
    return canonical_url(public) or public.rstrip("/")


def link_resource() -> str:
    """What a link gives access to: the REST API, of which only the routes open to links
    answer it (``syna.auth.principal.allow_links``)."""
    return f"{issuer()}/api/v1"


def available() -> bool:
    """OAuth carries credentials: only over https, or plain http to this machine."""
    if canonical_url(get_settings().public_base_url) is None:
        return False
    parts = urlsplit(issuer())
    return parts.scheme == "https" or (
        parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS
    )
