"""The person's Google account: connecting it in the browser, its state, disconnecting it."""

import logging
import re
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from syna.auth.principal import OptionalPrincipalDep, SessionPrincipalDep, allow_guests
from syna.config import get_settings
from syna.db import SessionDep
from syna.errors import responses
from syna.google import accounts, meet

router = APIRouter(prefix="/google", tags=["google"])


class GoogleAccountOut(BaseModel):
    connected: bool
    email: str | None = Field(description="The address of the connected Google account.")
    scopes: list[str] = Field(description="What the person allowed Syna to do.")
    meet: bool = Field(description="Starting a call can create a Google Meet meeting with it.")
    connected_at: datetime | None


def _redirect(url: str) -> RedirectResponse:
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(accounts.FLOW_COOKIE, path=accounts.FLOW_COOKIE_PATH)
    return response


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
        meet=meet.SCOPE in account.scopes,
        connected_at=account.updated_at,
    )


@router.delete("/account", status_code=status.HTTP_204_NO_CONTENT, responses=responses(403))
async def disconnect_google_account(principal: SessionPrincipalDep, session: SessionDep) -> None:
    """Revoke the grant at Google and forget it. Nothing to do when none is connected."""
    await accounts.disconnect(session, principal.user_id)
    await session.commit()


@router.get(
    "/connect",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    responses=responses(403),
)
async def connect_google_account(
    principal: SessionPrincipalDep,
    next_path: Annotated[str | None, Query(alias="next", max_length=2000)] = None,
) -> RedirectResponse:
    """Navigate the browser here to connect a Google account, for Google Meet calls.

    Redirects to Google, which sends the browser back to `/google/callback`; `next` is the
    path of the app to land on afterwards, with `google=connected` or
    `google_error=<code>` added (`google.not_configured` when the instance has no Google
    OAuth client).
    """
    try:
        url, flow = accounts.begin(principal.user_id, [meet.SCOPE], next_path)
    except accounts.GoogleError as failure:
        return _redirect(accounts.return_url(next_path, google_error=failure.code))
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        accounts.FLOW_COOKIE,
        flow,
        max_age=accounts.FLOW_LIFETIME,
        path=accounts.FLOW_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().secure_cookies,
    )
    return response


@router.get("/callback", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def complete_google_connection(
    request: Request,
    principal: OptionalPrincipalDep,
    session: SessionDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """The redirect URI registered in the Google OAuth client of the instance.

    Lands on the path the connection started from, with `google=connected` or
    `google_error=<code>`: `google.invalid_state`, `google.denied`, `google.scope_denied`,
    `google.scope_unexpected`, `google.refused`, `google.email_missing`, `google.unreachable` or
    `google.not_configured`.
    """
    flow = accounts.read_flow(request.cookies.get(accounts.FLOW_COOKIE))
    next_path = flow.get("next") if flow else None
    signed_in = principal.user_id if principal and principal.token_id is None else None
    try:
        flow, user_id = accounts.check_flow(flow, state, signed_in)
        if error or not code:
            raise accounts.GoogleError("google.denied", "Google did not complete the connection")
        await accounts.complete(session, user_id, flow, code)
    except accounts.GoogleError as failure:
        await session.rollback()
        return _redirect(accounts.return_url(next_path, google_error=failure.code))
    await session.commit()
    return _redirect(accounts.return_url(next_path, google="connected"))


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
