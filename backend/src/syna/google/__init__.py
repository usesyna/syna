"""Google accounts of people: signing in with Google once, so Syna can act for them.

The instance operator creates one OAuth client in the Google Cloud console and sets
``SYNA_GOOGLE_CLIENT_ID`` and ``SYNA_GOOGLE_CLIENT_SECRET``; its redirect URI is
``<SYNA_PUBLIC_BASE_URL>/api/v1/google/callback``, and the Google Meet REST API is enabled
in its project (otherwise Google refuses every meeting). Without both values nothing of
this domain is offered: the capability ``google_sign_in`` is not reported, connecting is
refused and calls never reach Google. A grant is used only with the OAuth client that
issued it (``client_id``), and belongs to that client's Cloud project (``oauth.project``):
with another client, even of the same project, the person connects again.

Connecting (``syna.google.accounts``)
-------------------------------------
1. ``POST /google/connect`` (a browser session, so a cross-site page cannot start it)
   answers with the URL at Google, with ``state``, a PKCE challenge (S256),
   ``access_type=offline`` and the scopes asked for: ``openid`` and ``email`` to name the
   account, plus what the features need (``meetings.space.created`` for Google Meet
   calls, ``calendar.readonly`` for the calendar), nothing else. The attempt is kept on
   the server (``google_connect_attempts``: the hash of ``state``, the encrypted
   verifier, the person and their session) for ten minutes; several tabs each have their
   own.
2. Google sends the browser back to ``/google/callback``: the attempt ``state`` names
   must be one of this very session, and is deleted before anything else, so a code
   arriving twice is used once; the code is exchanged for tokens, the scopes
   granted must be exactly those asked for (``include_granted_scopes=false``: never
   folded with earlier grants of the client), and the refresh token is stored encrypted with
   ``syna.crypto``, one Google account per person, with the granted scopes.
3. ``DELETE /google/account`` stops using the grant at once and revokes it at Google;
   deactivating the account does the same. Google ends every token of a person for the
   project when one is revoked, so a grant is revoked only while nobody in Syna keeps one
   of the same Google account (``subject``) and project, and a person reconnecting with
   fewer permissions keeps the grant they had. A grant refused while connecting is given
   back the same way; one whose id token names no Google account is kept until the
   periodic task has asked Google whose it is (with the client that issued it: a fresh id
   token, or else ``userinfo``), or revoked once nobody in Syna keeps a grant in the
   project, connections to it held off meanwhile. A revocation Google does not confirm (a timeout,
   an outage, any answer but success or ``invalid_token``) is kept encrypted in
   ``google_revocations`` and tried again (``google.retry_revocations``) after 15
   minutes, then twice as long after each failure, up to once a day, until Google confirms
   or answers ``invalid_token``; after 30 days the audit log says so once, and the retries
   go on. Connecting the same Google account again, in the same project, cancels it.
   Connecting, disconnecting and deactivating lock the person's account, which a call
   share-locks while it creates its meeting.

Tokens never reach the browser and are never logged; the audit log keeps
``google_account.connect`` with the scopes, ``google_account.disconnect`` with what became
of the grant, and ``google_account.revoke`` for the revocations tried again. Requests to
Google go through ``syna.net`` (tests replace :data:`syna.google.oauth.transport`).

Using it
--------
* Google Meet calls (``syna.google.meet``, used by ``syna.messaging.calls``).
* Google Calendar connections (``syna.google.connections``): a personal connection whose
  sign-in method is ``account`` runs with the grant of its owner, which must allow reading
  the calendar (``POST /google/connect`` with the feature ``calendar``; the scopes the
  account already allows are asked for again, so one feature never drops another).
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
