"""The endpoints of the Syna app (``syna.auth.app_access``)."""

from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from syna.auth import app_access
from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.auth.schemas import AppPlatform
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.workspaces.schemas import Name

router = APIRouter(prefix="/app")

Secret = Annotated[str, StringConstraints(min_length=1, max_length=256)]


# Sent by the sign-in page when the Syna app opened it.
ForApp = Annotated[
    str | None,
    Query(
        pattern=app_access.CHALLENGE,
        description="The PKCE challenge of the app the person signs in only to let in: the "
        "session of the browser ends when that app uses its code.",
    ),
]


class AppCodeCreate(BaseModel):
    challenge: str = Field(
        pattern=app_access.CHALLENGE, description="PKCE, S256: the challenge the app made."
    )
    name: Name = Field(description="How the person will tell this device from the others.")
    platform: AppPlatform


class AppCodeCreated(BaseModel):
    code: str = Field(description="To hand to the app within a minute. Good once.")


class AppCodeExchange(BaseModel):
    code: Secret
    verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$")


class AppRefresh(BaseModel):
    refresh_token: Secret


class AppTokens(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str
    refresh_token: str = Field(description="Replaces the one before, which is no longer good.")
    expires_in: int = Field(description="Seconds the access token lasts.")


class SocketTicketCreate(BaseModel):
    path: str = Field(
        pattern=r"^/realtime(/(pages|whiteboards)/[0-9a-f-]{36})?$",
        description="The path of the socket, under /api/v1.",
    )


class SocketTicketCreated(BaseModel):
    ticket: str = Field(
        description="Good once, for thirty seconds. Offer the subprotocols `syna` and "
        "`syna.ticket.<ticket>` when opening the socket."
    )


def _refused(tokens: app_access.Tokens | None) -> AppTokens:
    if tokens is None:
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED, "app.sign_in_again", "Sign in to the app again"
        )
    return AppTokens.model_validate(tokens)


@router.post("/codes", status_code=status.HTTP_201_CREATED)
async def create_app_code(
    payload: AppCodeCreate, principal: SessionPrincipalDep, session: SessionDep
) -> AppCodeCreated:
    """Let the Syna app in, from a browser the caller is signed in on.

    403 ``app.disabled`` while the instance does not accept the app,
    ``app.browser_required`` when the app itself asks, ``auth.two_step_confirmation_required``
    when an account with two-step verification has not confirmed it recently, and
    ``auth.recent_sign_in_required`` when the browser was signed in to for longer than a device
    may be.
    """
    code = await app_access.create_code(
        session,
        principal,
        challenge=payload.challenge,
        name=payload.name,
        platform=payload.platform,
    )
    await session.commit()
    return AppCodeCreated(code=code)


@router.post("/token", responses=responses(401, 403))
async def exchange_app_code(payload: AppCodeExchange, session: SessionDep) -> AppTokens:
    """Public: the app exchanges its code. One that is not good answers 401
    ``app.sign_in_again``."""
    await app_access.ensure_enabled(session)
    tokens = await app_access.exchange_code(session, payload.code, payload.verifier)
    await session.commit()
    return _refused(tokens)


@router.post("/refresh", responses=responses(401, 403))
async def refresh_app_tokens(payload: AppRefresh, session: SessionDep) -> AppTokens:
    """Public: new tokens for a device. 401 ``app.sign_in_again`` when it was signed out, or
    when the token was used before, which signs the device out; ``app.sign_in_expired`` ninety
    days after the person signed in."""
    tokens = await app_access.refresh(session, payload.refresh_token)
    await session.commit()
    return _refused(tokens)


@router.post("/sign-out", status_code=status.HTTP_204_NO_CONTENT)
async def sign_out_app(payload: AppRefresh, session: SessionDep) -> None:
    """Public: sign out the device of this refresh token."""
    await app_access.sign_out(session, payload.refresh_token)
    await session.commit()


@router.post("/socket-tickets", status_code=status.HTTP_201_CREATED)
async def create_socket_ticket(
    payload: SocketTicketCreate, principal: SessionPrincipalDep, session: SessionDep
) -> SocketTicketCreated:
    """A ticket for one WebSocket: the app has no cookie to open it with."""
    assert principal.session_id is not None
    ticket = await app_access.create_ticket(session, principal.session_id, payload.path)
    await session.commit()
    return SocketTicketCreated(ticket=ticket)


allow_guests(create_app_code, create_socket_ticket)
