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
:data:`REFRESH_IDLE_LIFETIME` without one. A refresh token used again after its
rotation is refused; past :data:`REFRESH_REUSE_GRACE` the grant is revoked, as
the token was likely copied.

Metadata (RFC 9728 and RFC 8414) is served under ``/.well-known/`` and every URL
comes from ``SYNA_PUBLIC_BASE_URL``, never from the request.

Events: ``token.create`` (with ``oauth``) and ``token.revoke`` of the token.
"""

from datetime import timedelta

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
