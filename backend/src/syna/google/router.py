"""The person's Google account: connecting it in the browser, its state, disconnecting it."""

import logging
import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from syna.auth.principal import OptionalPrincipalDep, SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.google import accounts, meet
from syna.google.connections import CALENDAR_SCOPE

router = APIRouter(prefix="/google", tags=["google"])


class GoogleAccountOut(BaseModel):
    connected: bool
    email: str | None = Field(description="The address of the connected Google account.")
    scopes: list[str] = Field(description="What the person allowed Syna to do.")
    meet: bool = Field(
        description="Starting a call can create a Google Meet meeting with it: the grant allows "
        "it and the instance's Google OAuth client can use it now."
    )
    calendar: bool = Field(
        default=False,
        description="A Google Calendar connection can sign in with it: the grant allows reading "
        "the calendar and the instance's Google OAuth client can use it now.",
    )
    connected_at: datetime | None


# What each feature asks Google for, over the scopes naming the account.
FEATURE_SCOPES = {"meet": meet.SCOPE, "calendar": CALENDAR_SCOPE}


class GoogleConnectIn(BaseModel):
    next: str | None = Field(
        default=None,
        max_length=2000,
        description="The path of the app to land on afterwards (never another site).",
    )
    features: list[Literal["meet", "calendar"]] = Field(
        default_factory=lambda: ["meet"],
        min_length=1,
        max_length=2,
        description="What the connection is for: `meet` (Google Meet calls) and `calendar` "
        "(reading the calendar, for a Google Calendar connection). What the connected account "
        "already allows is asked for again, so connecting for one feature keeps the others.",
    )


class GoogleConnectOut(BaseModel):
    url: str = Field(description="Google's consent page, for the browser to navigate to.")


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND)


@router.get("/account", responses=responses(403))
async def get_google_account(
    principal: SessionPrincipalDep, session: SessionDep
) -> GoogleAccountOut:
    """The caller's connected Google account, if any. Tokens never leave the server."""
    account = await accounts.get_account(session, principal.user_id)
    if account is None:
        return GoogleAccountOut(
            connected=False, email=None, scopes=[], meet=False, connected_at=None
        )
    return GoogleAccountOut(
        connected=True,
        email=account.email,
        scopes=account.scopes,
        meet=accounts.usable(account) and meet.SCOPE in account.scopes,
        calendar=accounts.usable(account) and CALENDAR_SCOPE in account.scopes,
        connected_at=account.updated_at,
    )


class GoogleDisconnectOut(BaseModel):
    revocation: Literal["revoked", "pending", "shared", "abandoned", "none"] = Field(
        description="What became of the access, which Syna stops using at once: `revoked` "
        "(Google confirmed it ended), `pending` (Google has yet to confirm: Syna keeps asking, "
        "also when nothing is connected any more but an earlier access is still being "
        "revoked), `shared` (someone else in Syna connected the same Google account, whose "
        "access revoking would end too: Google keeps it until they disconnect), `abandoned` "
        "(the stored access cannot be read, so Syna cannot ask Google to end it) or `none` "
        "(nothing was connected)."
    )


@router.delete("/account", responses=responses(403))
async def disconnect_google_account(
    principal: SessionPrincipalDep, session: SessionDep
) -> GoogleDisconnectOut:
    """Stop using the connected Google account at once and revoke its grant at Google."""
    revocation = await accounts.disconnect(session, principal.user_id)
    await session.commit()
    return GoogleDisconnectOut(revocation=revocation or "none")


@router.post("/connect", responses=responses(403, 409, 422))
async def connect_google_account(
    payload: GoogleConnectIn, principal: SessionPrincipalDep, session: SessionDep
) -> GoogleConnectOut:
    """Start connecting a Google account, for Google Meet calls or the calendar: the browser
    then navigates to `url`.

    Google sends the browser back to `/google/callback`, which lands on `next` with
    `google=connected` or `google_error=<code>` added. Each start is its own attempt, used
    once and only by the browser session that started it, for ten minutes. 409
    `google.not_configured` when the instance has no Google OAuth client.
    """
    if principal.session_id is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    wanted = {FEATURE_SCOPES[feature] for feature in payload.features}
    current = await accounts.get_account(session, principal.user_id)
    if current is not None and accounts.usable(current):
        wanted |= set(FEATURE_SCOPES.values()) & set(current.scopes)
    scopes = [scope for scope in FEATURE_SCOPES.values() if scope in wanted]
    try:
        url = await accounts.begin(
            session, principal.user_id, principal.session_id, scopes, payload.next
        )
    except accounts.GoogleError as failure:
        raise ApiError(status.HTTP_409_CONFLICT, failure.code, failure.detail) from None
    await session.commit()
    return GoogleConnectOut(url=url)


@router.get("/callback", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def complete_google_connection(
    principal: OptionalPrincipalDep,
    session: SessionDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """The redirect URI registered in the Google OAuth client of the instance.

    Lands on the path the connection started from, with `google=connected` or
    `google_error=<code>`: `google.invalid_state` (on the profile, when no attempt of this
    browser session has this `state`), `google.denied`, `google.scope_denied`,
    `google.scope_unexpected`, `google.refused`, `google.email_missing`,
    `google.unreachable` or `google.not_configured`.
    """
    signed_in = principal if principal is not None and principal.token_id is None else None
    attempt = await accounts.take_attempt(
        session,
        state,
        signed_in.user_id if signed_in else None,
        signed_in.session_id if signed_in else None,
    )
    # Used once, however it ends: the same code coming back again finds nothing.
    await session.commit()
    if attempt is None or signed_in is None:
        return _redirect(accounts.return_url(None, google_error="google.invalid_state"))
    try:
        if error or not code:
            raise accounts.GoogleError("google.denied", "Google did not complete the connection")
        assert signed_in.session_id is not None  # take_attempt matched a session
        await accounts.complete(session, signed_in.user_id, signed_in.session_id, attempt, code)
    except accounts.GoogleError as failure:
        # Nothing is kept, except a grant given back that Google has yet to confirm.
        await session.commit()
        return _redirect(accounts.return_url(attempt.next_path, google_error=failure.code))
    await session.commit()
    return _redirect(accounts.return_url(attempt.next_path, google="connected"))


# --- Logs -------------------------------------------------------------------

_CALLBACK_QUERY = re.compile(r"(/google/callback)\?[^\s\"]*")


class RedactGoogleCallback(logging.Filter):
    """Keeps the code and state Google sends back out of the access log of the server."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _CALLBACK_QUERY.sub(r"\1?<redacted>", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        elif isinstance(record.msg, str):
            record.msg = _CALLBACK_QUERY.sub(r"\1?<redacted>", record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(RedactGoogleCallback())


allow_guests(
    get_google_account,
    disconnect_google_account,
    connect_google_account,
    complete_google_connection,
)
