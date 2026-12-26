"""The consent page of the web application: what a client asks for, approved or denied."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response, status
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from syna import permissions
from syna.auth import two_step
from syna.auth.principal import SessionPrincipalDep, principal_of_user
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.oauth import AUTHORIZATION_CODE_LIFETIME, LINK_SCOPE, available, issuer
from syna.oauth.endpoints import NO_STORE
from syna.oauth.models import OAuthAuthorization, OAuthClient
from syna.oauth.provider import client_name, local_app, redirect_origin
from syna.security import hash_token, new_token


def _available() -> None:
    """The consent page answers only while the instance offers OAuth, like its endpoints."""
    if not available():
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "oauth.unavailable",
            "OAuth needs SYNA_PUBLIC_BASE_URL on https",
        )


router = APIRouter(prefix="/oauth", tags=["oauth"], dependencies=[Depends(_available)])


class OAuthRequestOut(BaseModel):
    """A client asking to connect to the MCP server. Its name and address are the client's
    own words: the host it redirects to is what identifies it."""

    client_name: str
    client_uri: str | None
    redirect_uri: str
    redirect_origin: str = Field(
        description="Where the connection is sent, scheme and port included: show it whole."
    )
    local_app: bool = Field(
        description="The connection goes to an app on the person's device, not to a website."
    )
    linked_server: bool = Field(
        description="Another Syna server asks, so that the person works here from there: not "
        "an app for the MCP server."
    )
    expires_at: datetime


class OAuthApproval(BaseModel):
    workspace_id: uuid.UUID | None = Field(description="Null: every workspace of the person.")
    read_only: bool
    include_conversations: bool


class OAuthRedirect(BaseModel):
    redirect_to: str = Field(description="Where to send the browser: back to the client.")


def _not_found() -> ApiError:
    return ApiError(
        status.HTTP_404_NOT_FOUND,
        "oauth.request_not_found",
        "This connection request has expired or was already answered",
    )


async def _pending(session, request_id: uuid.UUID) -> tuple[OAuthAuthorization, OAuthClient]:
    """The request waiting for an answer, locked until the transaction ends."""
    row = (
        await session.execute(
            select(OAuthAuthorization, OAuthClient)
            .join(OAuthClient, OAuthClient.id == OAuthAuthorization.client_id)
            .where(
                OAuthAuthorization.id == request_id,
                OAuthAuthorization.user_id.is_(None),
                OAuthAuthorization.expires_at > func.clock_timestamp(),
            )
            .with_for_update(of=OAuthAuthorization)
        )
    ).one_or_none()
    if row is None:
        raise _not_found()
    return row.tuple()


@router.get("/requests/{request_id}", responses=responses(404))
async def get_oauth_request(
    request_id: uuid.UUID, _: SessionPrincipalDep, session: SessionDep
) -> OAuthRequestOut:
    request, client = await _pending(session, request_id)
    uri = client.registration.get("client_uri")
    return OAuthRequestOut(
        client_name=client_name(client.registration),
        client_uri=uri if isinstance(uri, str) else None,
        redirect_uri=request.redirect_uri,
        redirect_origin=redirect_origin(request.redirect_uri),
        local_app=local_app(request.redirect_uri),
        linked_server=request.scopes == [LINK_SCOPE],
        expires_at=request.expires_at,
    )


@router.post("/requests/{request_id}/approve", responses=responses(403, 404))
async def approve_oauth_request(
    request_id: uuid.UUID,
    payload: OAuthApproval,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> OAuthRedirect:
    """Give the client a code for a token with these limits, like a personal access token.

    With two-step verification on, a second step must have been confirmed recently
    (``POST /auth/two-step/confirm``).
    """
    await two_step.ensure_recently_confirmed(session, principal)
    request, _ = await _pending(session, request_id)
    if payload.workspace_id is not None:
        await permissions.require_workspace_access(
            session, await principal_of_user(session, principal.user_id), payload.workspace_id
        )
    code = new_token()
    request.user_id = principal.user_id
    request.workspace_id = payload.workspace_id
    request.read_only = payload.read_only
    # A linked server shows no conversations.
    request.include_conversations = payload.include_conversations and request.scopes != [LINK_SCOPE]
    request.code_hash = hash_token(code)
    request.expires_at = datetime.now(UTC) + AUTHORIZATION_CODE_LIFETIME
    redirect = construct_redirect_uri(
        request.redirect_uri, code=code, state=request.state, iss=issuer()
    )
    await session.commit()
    # It carries the code.
    response.headers.update(NO_STORE)
    return OAuthRedirect(redirect_to=redirect)


@router.post("/requests/{request_id}/deny", responses=responses(404))
async def deny_oauth_request(
    request_id: uuid.UUID, _: SessionPrincipalDep, session: SessionDep, response: Response
) -> OAuthRedirect:
    request, _client = await _pending(session, request_id)
    await session.execute(delete(OAuthAuthorization).where(OAuthAuthorization.id == request.id))
    redirect = construct_redirect_uri(
        request.redirect_uri, error="access_denied", state=request.state, iss=issuer()
    )
    await session.commit()
    response.headers.update(NO_STORE)
    return OAuthRedirect(redirect_to=redirect)
