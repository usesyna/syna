"""Google accounts of people: signing in with Google once, so Syna can act for them.

The instance operator creates one OAuth client in the Google Cloud console and sets
``SYNA_GOOGLE_CLIENT_ID`` and ``SYNA_GOOGLE_CLIENT_SECRET``; its redirect URI is
``<SYNA_PUBLIC_BASE_URL>/api/v1/google/callback``. Without both values nothing of this
domain is offered: the capability ``google_sign_in`` is not reported, connecting is
refused and calls never reach Google.

Connecting (``syna.google.accounts``)
-------------------------------------
1. ``GET /google/connect`` (a browser session) redirects to Google with ``state`` and a
   PKCE challenge (S256), ``access_type=offline`` and the scopes asked for: ``openid`` and
   ``email`` to name the account, plus what the feature needs
   (``meetings.space.created`` for Google Meet calls), nothing else. ``state``, the
   verifier and the person it was started by travel in a short-lived, encrypted,
   http-only cookie.
2. Google sends the browser back to ``/google/callback``: the state must be the cookie's
   own and the session the same person's; the code is exchanged for tokens, the scopes
   granted must be exactly those asked for (``include_granted_scopes=false``: never
   folded with earlier grants of the client), and the refresh token is stored encrypted with
   ``syna.crypto``, one Google account per person, with the granted scopes.
3. ``DELETE /google/account`` revokes the token at Google and forgets it; deactivating
   the account does the same.

Tokens never reach the browser and are never logged; the audit log keeps
``google_account.connect`` and ``google_account.disconnect`` with the scopes. Requests to
Google go through ``syna.net`` (tests replace :data:`syna.google.oauth.transport`).

Using it
--------
* Google Meet calls (``syna.google.meet``, used by ``syna.messaging.calls``).
* :func:`syna.google.accounts.connector_credentials` gives the stored grant in the shape
  of the ``oauth`` sign-in of ``syna_connector_google_common``, for Google connections.
"""

from syna.config import get_settings


def configured() -> bool:
    """Whether the instance has a Google OAuth client."""
    settings = get_settings()
    return bool(settings.google_client_id and settings.google_client_secret)


def capabilities() -> tuple[str, ...]:
    return ("google_sign_in",) if configured() else ()


# Deactivating an account forgets its Google account: the subscriber registers on import.
from syna.google import accounts as _accounts  # noqa: E402, F401
