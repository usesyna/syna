"""Authentication: who is calling.

A request is authenticated either by the session cookie or by a personal
access token sent as ``Authorization: Bearer``. The Syna app, which has no cookie,
sends the access token of its device there (``syna.auth.app_access``) and is then
exactly the session behind it. The MCP server also accepts the
access tokens of OAuth grants (:func:`principal_from_mcp_token`), and the routes
open to linked servers those of the grants made for them. All resolve to a
:class:`Principal`, which is all that ``syna.permissions`` needs to decide what
the caller can reach. Credentials of a deactivated account resolve to nobody.

A principal also says whether its credential satisfies the two-step
verification that a workspace can require (``two_step_verified``): a session
of an account with two-step verification on, or opened through single sign-on
(the identity provider is responsible for the second factor); a token of an
account with two-step verification on, or of an account without a password,
which signs in only through single sign-on.

Callers limited to a list of routes
-----------------------------------
Three kinds of callers reach only the route handlers registered for them, by the
domains that serve them. The checks run in this order:

1. A bot (``syna.messaging.bots``) authenticates with tokens of its own
   account, of kind ``bot``; its principal has ``is_bot`` set. It reaches only
   the handlers of :func:`allow_bots`: every other route answers 401
   ``bot.not_allowed`` before its handler runs, routes where authentication is
   optional included. A bot has no session and no workspace membership: it is
   never a guest nor a member, and ``syna.permissions`` gives it nothing.
2. A person who is only a guest (a guest of some workspaces, a member of none:
   :func:`is_guest_only`) reaches only the handlers of :func:`allow_guests`
   among the authenticated routes: every other one answers 403
   ``permission.guest_not_allowed``. Those handlers still decide what a guest
   reaches (``syna.permissions``, ``Role.GUEST``).

3. Another Syna server working for a person (``syna.linked``) authenticates with the
   access token of a grant made for that alone; its principal has ``is_linked`` set. It
   reaches only the handlers of :func:`allow_links`, while the instance accepts links:
   every other route answers 403 ``linked.route_not_open``.

Everyone else is not limited here. A handler on both lists serves bots and
guests; one on neither serves members only.
"""

import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, status
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Select, and_, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.agents.models import Agent, AgentRun
from syna.auth.models import (
    AppDevice,
    PersonalAccessToken,
    SessionMethod,
    User,
    UserKind,
    UserSession,
)
from syna.auth.token_locks import token_call_lock
from syna.auth.token_usage import record_token_use
from syna.claude_code.models import ClaudeCodeBinding
from syna.db import SessionDep
from syna.errors import ApiError, declares
from syna.instance.models import InstanceSetting
from syna.instance.settings import get_settings as get_instance_settings
from syna.oauth import link_resource
from syna.oauth.models import OAuthGrant
from syna.ratelimit import RateLimiter
from syna.security import APP_ACCESS_PREFIX, OAUTH_ACCESS_PREFIX, PAT_PREFIX, hash_token
from syna.workspaces.models import Role, WorkspaceMember

SESSION_COOKIE = "syna_session"

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_bearer = HTTPBearer(auto_error=False, description="Personal access token (`syna_pat_...`).")
_cookie = APIKeyCookie(name=SESSION_COOKIE, auto_error=False, description="Browser session.")


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller and the limits of the credential it used.

    The limits only ever narrow what the user can reach; ``syna.permissions``
    applies them.
    """

    user_id: uuid.UUID
    # Set when the credential is a token scoped to a single workspace.
    workspace_id: uuid.UUID | None = None
    read_only: bool = False
    # None for a browser session.
    token_id: uuid.UUID | None = None
    # Set when the token is limited to some projects.
    project_ids: frozenset[uuid.UUID] | None = None
    # Set when the token cannot read above a level.
    max_level_rank: int | None = None
    # Tokens only: whether the token reaches content restricted to an audience its
    # owner is in. A browser session always does.
    include_conversations: bool = False
    # Set for a browser session.
    session_id: uuid.UUID | None = None
    # Whether the credential satisfies a workspace that requires two-step verification.
    two_step_verified: bool = False
    # A token of a bot account: only the handlers of ``allow_bots`` accept it.
    is_bot: bool = False
    # Another Syna server working for the person: only the handlers of ``allow_links`` accept it.
    is_linked: bool = False
    # A read-only Claude Code binding cannot send instance-level feedback.
    strict_read_only: bool = False
    # The credential of one run of an agent (``syna.agents``): the account the agent posts
    # with. It reaches the private conversations that account was added to, never the other
    # ones of the admin who set the agent up, nor their private pages.
    agent_account_id: uuid.UUID | None = None
    # Who asked for that run, if someone did: it reaches no private conversation they do not.
    asked_by_id: uuid.UUID | None = None
    # The OAuth access token a call was admitted with (its hash): the call lasts only as long
    # as that very token (:func:`oauth_access_holds`). Not part of what the credential allows.
    oauth_access_hash: str | None = field(default=None, compare=False)
    token_name: str | None = field(default=None, compare=False)


# --- Callers limited to a list of routes --------------------------------------------------

Endpoint = Callable[..., object]

# The route handlers (the functions decorated with the route) each limited kind of caller
# may call.
_bot_endpoints: set[Endpoint] = set()
_guest_endpoints: set[Endpoint] = set()
_link_endpoints: set[Endpoint] = set()

# Calls another server may make with one grant. A page there takes a few.
link_calls = RateLimiter(limit=600, window=60.0)


def allow_bots(*endpoints: Endpoint) -> None:
    """Let bot tokens call these route handlers."""
    _bot_endpoints.update(endpoints)


def allow_guests(*endpoints: Endpoint) -> None:
    """Let accounts that are only guests call these route handlers."""
    _guest_endpoints.update(endpoints)


def allow_links(*endpoints: Endpoint) -> None:
    """Let another Syna server call these route handlers for a person who linked it."""
    _link_endpoints.update(endpoints)


def endpoints_of(router: APIRouter) -> list[Endpoint]:
    """Every route handler of a router, for a domain whose routes are all open to a kind."""
    return [
        context.original_route.endpoint
        for context in iter_route_contexts(router.routes)
        if isinstance(context.original_route, APIRoute)
    ]


def _endpoint(request: Request) -> Endpoint | None:
    return getattr(request.scope.get("route"), "endpoint", None)


def bot_allowed(request: Request) -> bool:
    """Whether the route the request was matched to accepts bots."""
    return _endpoint(request) in _bot_endpoints


def guest_allowed(request: Request) -> bool:
    """Whether the route the request was matched to accepts accounts that are only guests."""
    return _endpoint(request) in _guest_endpoints


def link_allowed(request: Request) -> bool:
    """Whether the route the request was matched to accepts linked servers."""
    return _endpoint(request) in _link_endpoints


async def is_guest_only(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the account is a guest somewhere and a member nowhere."""
    roles = set(
        await session.scalars(
            select(WorkspaceMember.role).where(WorkspaceMember.user_id == user_id).distinct()
        )
    )
    return roles == {Role.GUEST}


def app_admitted():
    """Whether a session is one of a browser, or of the app while the instance accepts it."""
    return or_(
        ~select(AppDevice.id).where(AppDevice.session_id == UserSession.id).exists(),
        ~select(InstanceSetting.id)
        .where(InstanceSetting.key == "app_enabled", InstanceSetting.value == literal(False, JSONB))
        .exists(),
    )


def _session_principal_row() -> Select:
    """The sessions of active people, with what their principal needs (expiry aside)."""
    return (
        select(
            UserSession.id,
            UserSession.user_id,
            or_(
                UserSession.method == SessionMethod.OIDC,
                User.two_step_enabled_at.is_not(None),
            ).label("two_step_verified"),
        )
        .join(User, User.id == UserSession.user_id)
        .where(
            User.is_active,
            # A bot never has a session, whatever was done to its account.
            User.kind == UserKind.PERSON,
            app_admitted(),
        )
    )


async def active_session_principals(session: AsyncSession, user_id: uuid.UUID) -> list[Principal]:
    """The distinct access contexts of a person's active browser sessions."""
    verified = {
        row.two_step_verified
        for row in await session.execute(
            _session_principal_row().where(
                UserSession.user_id == user_id, UserSession.expires_at > func.clock_timestamp()
            )
        )
    }
    return [Principal(user_id=user_id, two_step_verified=value) for value in sorted(verified)]


async def principal_from_session_token(session: AsyncSession, token: str) -> Principal | None:
    row = (
        await session.execute(
            _session_principal_row().where(
                UserSession.token_hash == hash_token(token),
                UserSession.expires_at > func.now(),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return Principal(
        user_id=row.user_id, session_id=row.id, two_step_verified=row.two_step_verified
    )


async def principal_from_app_token(session: AsyncSession, token: str) -> Principal | None:
    """The principal of the Syna app on a device: that of its session, as in a browser."""
    session_id = await session.scalar(
        select(AppDevice.session_id).where(
            AppDevice.access_hash == hash_token(token),
            AppDevice.access_expires_at > func.clock_timestamp(),
        )
    )
    return await principal_of_session(session, session_id) if session_id else None


async def principal_of_session(
    session: AsyncSession, session_id: uuid.UUID, *, lock: bool | Literal["no_key_update"] = False
) -> Principal | None:
    """The principal of a browser session for work done on its behalf after its request was
    authenticated (a tool the assistant calls), or None when it no longer authenticates:
    signed out, expired by the clock or its person deactivated.

    With ``lock`` a sign-out either came first and is seen here, or waits for the
    transaction. Use ``"no_key_update"`` to serialize writers using this session."""
    stmt = _session_principal_row().where(
        UserSession.id == session_id, UserSession.expires_at > func.clock_timestamp()
    )
    if lock:
        stmt = stmt.with_for_update(
            read=lock is True, key_share=lock == "no_key_update", of=UserSession
        )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    return Principal(
        user_id=row.user_id, session_id=row.id, two_step_verified=row.two_step_verified
    )


def user_two_step_verified(*, include_active_sessions: bool = False):
    """Whether a user satisfies a workspace's requirement for background work."""
    verified = or_(User.two_step_enabled_at.is_not(None), User.password_hash.is_(None))
    if include_active_sessions:
        oidc = (
            select(UserSession.id)
            .where(
                UserSession.user_id == User.id,
                UserSession.method == SessionMethod.OIDC,
                UserSession.expires_at > func.clock_timestamp(),
            )
            .correlate(User)
            .exists()
        )
        verified |= and_(User.kind == UserKind.PERSON, oidc)
    return verified


async def principal_of_user(
    session: AsyncSession, user_id: uuid.UUID, *, include_active_sessions: bool = False
) -> Principal:
    """The principal of background work done for a person (an import, a connection sync).

    It satisfies a workspace's two-step requirement as the person's own tokens do:
    when they have turned two-step verification on or sign in only with single sign-on.
    Session preferences can also account for verified single sign-on sessions active now.
    """
    verified = user_two_step_verified(include_active_sessions=include_active_sessions)
    return Principal(
        user_id=user_id,
        two_step_verified=bool(await session.scalar(select(verified).where(User.id == user_id))),
    )


async def principals_of_users(
    session: AsyncSession, user_ids: Collection[uuid.UUID]
) -> list[Principal]:
    """:func:`principal_of_user` for each of these people, in the order of their ids, with one
    query."""
    if not user_ids:
        return []
    verified = dict(
        (
            await session.execute(
                select(User.id, user_two_step_verified()).where(User.id.in_(user_ids))
            )
        ).all()
    )
    return [
        Principal(user_id=user_id, two_step_verified=bool(verified.get(user_id)))
        for user_id in sorted(user_ids)
    ]


def _valid_token() -> Select:
    """The tokens that authenticate now, with what their principal needs of the owner.

    Expiry is compared with the clock at the moment of the check, never with the start of
    the transaction (``now()``): a call that waited must not outlive its token."""
    return (
        select(
            PersonalAccessToken,
            or_(User.two_step_enabled_at.is_not(None), User.password_hash.is_(None)),
            User.kind,
            select(ClaudeCodeBinding.id)
            .where(ClaudeCodeBinding.token_id == PersonalAccessToken.id)
            .exists(),
            select(Agent.user_id)
            .join(AgentRun, AgentRun.agent_id == Agent.id)
            .where(AgentRun.token_id == PersonalAccessToken.id)
            .correlate(PersonalAccessToken)
            .scalar_subquery(),
            select(AgentRun.asked_by_id)
            .where(AgentRun.token_id == PersonalAccessToken.id)
            .correlate(PersonalAccessToken)
            .scalar_subquery(),
        )
        .join(User, User.id == PersonalAccessToken.user_id)
        .where(
            or_(
                PersonalAccessToken.expires_at.is_(None),
                PersonalAccessToken.expires_at > func.clock_timestamp(),
            ),
            User.is_active,
            confirmed_access_token(),
        )
    )


def confirmed_access_token():
    return (
        ~select(ClaudeCodeBinding.id)
        .where(
            ClaudeCodeBinding.token_id == PersonalAccessToken.id,
            ClaudeCodeBinding.installation_id.is_(None),
        )
        .exists()
    )


async def principal_of_token(
    session: AsyncSession, token_id: uuid.UUID, *, lock: bool = False
) -> Principal | None:
    """The principal of a token for work done later on its behalf (a scheduled message), or
    None when it no longer authenticates: revoked, expired or its owner deactivated.

    With ``lock`` the token's row is held FOR KEY SHARE until the transaction ends.
    Access changes take FOR UPDATE or delete the row. Usage updates can run concurrently.
    """
    stmt = (
        _valid_token()
        .where(PersonalAccessToken.id == token_id)
        .execution_options(populate_existing=True)
    )
    if lock:
        async with token_call_lock(session, token_id):
            row = (
                await session.execute(
                    stmt.with_for_update(read=True, key_share=True, of=PersonalAccessToken)
                )
            ).one_or_none()
    else:
        row = (await session.execute(stmt)).one_or_none()
    return None if row is None else _token_principal(*row)


async def principal_from_access_token(session: AsyncSession, token: str) -> Principal | None:
    """Resolve a personal access token and record its use."""
    if not token.startswith(PAT_PREFIX):
        return None
    token_hash = hash_token(token)
    row = (
        await session.execute(_valid_token().where(PersonalAccessToken.token_hash == token_hash))
    ).one_or_none()
    if row is None:
        return None
    record_token_use(row[0].id, token_hash)
    return _token_principal(*row)


async def principal_from_mcp_token(
    session: AsyncSession, token: str, *, resource: str
) -> Principal | None:
    """Resolve a token sent to the MCP server and record its use: a personal access token,
    or an access token issued through OAuth (``syna.oauth``) for this ``resource``, which
    authenticates there only and until its own expiry, earlier than its grant's."""
    if not token.startswith(OAUTH_ACCESS_PREFIX):
        return await principal_from_access_token(session, token)
    return await _principal_from_oauth_token(session, token, resource=resource)


async def principal_from_link_token(session: AsyncSession, token: str) -> Principal | None:
    """Resolve an access token issued to another Syna server for the REST API, while the
    instance accepts links."""
    if not (await get_instance_settings(session)).accept_links:
        return None
    principal = await _principal_from_oauth_token(session, token, resource=link_resource())
    return None if principal is None else replace(principal, is_linked=True)


async def _principal_from_oauth_token(
    session: AsyncSession, token: str, *, resource: str
) -> Principal | None:
    token_hash = hash_token(token)
    row = (
        await session.execute(
            _valid_token()
            .join(OAuthGrant, OAuthGrant.token_id == PersonalAccessToken.id)
            .where(
                PersonalAccessToken.token_hash == token_hash,
                OAuthGrant.access_expires_at > func.clock_timestamp(),
                OAuthGrant.resource == resource,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    record_token_use(row[0].id, token_hash)
    return replace(_token_principal(*row), oauth_access_hash=token_hash)


async def oauth_access_holds(session: AsyncSession, principal: Principal) -> bool:
    """For a call admitted with an OAuth access token: whether that token is still the one of
    its grant and has not expired, by the clock now. Scheduled work answers to the grant
    instead (:func:`principal_of_token`)."""
    if principal.oauth_access_hash is None:
        return True
    current = await session.scalar(
        select(OAuthGrant.id)
        .join(PersonalAccessToken, PersonalAccessToken.id == OAuthGrant.token_id)
        .where(
            PersonalAccessToken.id == principal.token_id,
            PersonalAccessToken.token_hash == principal.oauth_access_hash,
            OAuthGrant.access_expires_at > func.clock_timestamp(),
        )
    )
    return current is not None


def _token_principal(
    pat: PersonalAccessToken,
    two_step_verified: bool,
    kind: UserKind,
    claude_code: bool,
    agent_account_id: uuid.UUID | None,
    asked_by_id: uuid.UUID | None,
) -> Principal:
    return Principal(
        user_id=pat.user_id,
        workspace_id=pat.workspace_id,
        read_only=pat.read_only,
        token_id=pat.id,
        token_name=pat.name,
        project_ids=frozenset(pat.project_ids) if pat.project_ids is not None else None,
        max_level_rank=pat.max_level_rank,
        include_conversations=pat.include_conversations,
        two_step_verified=two_step_verified,
        is_bot=kind is UserKind.BOT,
        strict_read_only=pat.read_only and claude_code,
        agent_account_id=agent_account_id,
        asked_by_id=asked_by_id,
    )


async def still_valid(session: AsyncSession, principal: Principal) -> bool:
    """Whether the credential of a principal still authenticates, read again now.

    For work that outlasts the moment its request was authenticated (a model
    answering): a revoked token, an ended session or a deactivated account
    stops it before it hands anything further out. Expiry is compared with the clock.
    """
    if principal.token_id is not None:
        stmt = (
            select(PersonalAccessToken.id)
            .join(User, User.id == PersonalAccessToken.user_id)
            .where(
                PersonalAccessToken.id == principal.token_id,
                PersonalAccessToken.user_id == principal.user_id,
                confirmed_access_token(),
                or_(
                    PersonalAccessToken.expires_at.is_(None),
                    PersonalAccessToken.expires_at > func.clock_timestamp(),
                ),
            )
        )
    elif principal.session_id is not None:
        stmt = (
            select(UserSession.id)
            .join(User, User.id == UserSession.user_id)
            .where(
                UserSession.id == principal.session_id,
                UserSession.user_id == principal.user_id,
                UserSession.expires_at > func.clock_timestamp(),
            )
        )
    else:
        stmt = select(User.id).where(User.id == principal.user_id)
    if await session.scalar(stmt.where(User.is_active)) is None:
        return False
    return await oauth_access_holds(session, principal)


async def _principal_from_bearer(session: AsyncSession, token: str) -> Principal | None:
    if token.startswith(OAUTH_ACCESS_PREFIX):
        return await principal_from_link_token(session, token)
    if token.startswith(APP_ACCESS_PREFIX):
        return await principal_from_app_token(session, token)
    return await principal_from_access_token(session, token)


async def somebody_calls(session: AsyncSession, request: Request) -> bool:
    """Whether the request carries credentials that hold, before anything else of it is read."""
    bearer = await _bearer(request)
    if bearer is not None:
        return await _principal_from_bearer(session, bearer.credentials) is not None
    cookie = await _cookie(request)
    return bool(cookie) and await principal_from_session_token(session, cookie) is not None


@declares(401, writes=(403,))
async def optional_principal(
    request: Request,
    session: SessionDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    cookie: Annotated[str | None, Depends(_cookie)],
) -> Principal | None:
    """The caller, or None when the request carries no valid session.

    A bearer token takes precedence over the cookie and must be valid.
    Read-only tokens may report installed skills through their skills hook. Bot tokens
    are rejected on every route that does not accept bots (:func:`allow_bots`).
    """
    principal = None
    if bearer is not None:
        principal = await _principal_from_bearer(session, bearer.credentials)
        if principal is None:
            raise ApiError(
                status.HTTP_401_UNAUTHORIZED,
                "auth.invalid_token",
                "Invalid or expired access token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif cookie:
        principal = await principal_from_session_token(session, cookie)
    if principal is None:
        return None
    if principal.is_bot and not bot_allowed(request):
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "bot.not_allowed",
            "A bot token only reaches the messaging API of the conversations the bot was added to",
        )
    if principal.is_linked:
        _admit_link(request, principal)
    if principal.read_only and request.method not in _SAFE_METHODS:
        from syna.claude_code.router import report_synced_skills

        if not principal.strict_read_only or _endpoint(request) is not report_synced_skills:
            raise ApiError(
                status.HTTP_403_FORBIDDEN, "auth.token_read_only", "This access token is read-only"
            )
    if principal.token_id is not None and request.method not in _SAFE_METHODS:
        from syna.pages.service import AgentRevision

        session.info[AgentRevision] = AgentRevision.for_token(principal)
    events.set_actor(principal.user_id, principal.token_id)
    return principal


def _admit_link(request: Request, principal: Principal) -> None:
    if not link_allowed(request):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "linked.route_not_open",
            "A linked server does not reach this",
        )
    wait = link_calls.hit(str(principal.token_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "linked.too_many",
            "Too many requests from this linked server",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )


# The refusal of an account that is only a guest (403) is not declared on every route: it
# only happens on the routes that are not open to guests.
@declares(401)
async def current_principal(
    request: Request,
    session: SessionDep,
    principal: Annotated[Principal | None, Depends(optional_principal)],
) -> Principal:
    """The single authentication dependency of the API.

    A bot was already held to its routes by :func:`optional_principal`.
    """
    if principal is None:
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated")
    if (
        not principal.is_bot
        and not guest_allowed(request)
        and await is_guest_only(session, principal.user_id)
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.guest_not_allowed",
            "Guests take part only in the conversations they were added to",
        )
    return principal


@declares(403)
async def session_principal(
    principal: Annotated[Principal, Depends(current_principal)],
) -> Principal:
    """For account-level endpoints that a token must not reach (for example, minting tokens)."""
    if principal.token_id is not None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    return principal


PrincipalDep = Annotated[Principal, Depends(current_principal)]
OptionalPrincipalDep = Annotated[Principal | None, Depends(optional_principal)]
SessionPrincipalDep = Annotated[Principal, Depends(session_principal)]
