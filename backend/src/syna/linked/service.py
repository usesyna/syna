"""Linking another Syna server, using the link, and ending it.

Functions that take a session add and flush; the caller commits. None of them holds a
transaction open while the other server is asked something: it may take its time.
"""

import asyncio
import re
import unicodedata
import uuid
from collections.abc import Callable, Collection, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, TypeGuard
from urllib.parse import urlencode, urlsplit

from fastapi import status
from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events, jobs
from syna import oauth as syna_oauth
from syna.auth.models import User
from syna.auth.oidc import new_pkce_verifier, pkce_challenge
from syna.auth.principal import principal_of_session
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.instance.settings import InstanceSettings
from syna.linked import (
    ATTEMPT_LIFETIME,
    MAX_SERVERS,
    OLDEST_PROTOCOL,
    PROTOCOL,
    client,
)
from syna.linked.client import Answer, LinkFailure
from syna.linked.models import LinkedServer, LinkedServerAttempt, LinkedServerRevocation
from syna.oauth import LINK_CALLBACK_PATH, LINK_SCOPE, REFRESH_IDLE_LIFETIME
from syna.oauth.endpoints import AUTHORIZE_PATH, REGISTER_PATH, REVOKE_PATH, TOKEN_PATH
from syna.security import hash_token, new_token

HELLO_PATH = "/api/v1/linked/hello"
ME_PATH = "/api/v1/linked/me"
ATTEMPTS_PER_PERSON = 5
# An access token this close to its end is renewed before it is used.
RENEW_BEFORE = timedelta(seconds=60)
# Longer than a renewal can take: only a process that stopped leaves one unfinished.
RENEWAL = timedelta(seconds=client.ANSWER_TIMEOUT * 2)
# How often, and for how long, the others look whether it is done.
LOOK_AGAIN = 0.2
WAIT_AT_MOST = client.ANSWER_TIMEOUT
RETRY_AFTER = timedelta(minutes=5)
RETRY_AT_MOST = timedelta(hours=12)


# --- What went wrong ----------------------------------------------------------


_FAILURES: dict[str, tuple[int, str]] = {
    "unreachable": (status.HTTP_502_BAD_GATEWAY, "The other server does not answer"),
    "slow": (status.HTTP_502_BAD_GATEWAY, "The other server takes too long to answer"),
    "invalid": (
        status.HTTP_502_BAD_GATEWAY,
        "The other server gave an answer Syna does not understand",
    ),
    "blocked": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "This server may not connect to that address",
    ),
    "older": (status.HTTP_409_CONFLICT, "The other server is too old to be linked"),
    "newer": (status.HTTP_409_CONFLICT, "The other server is newer: update this one first"),
    "not_accepting": (
        status.HTTP_409_CONFLICT,
        "The other server does not accept links from other servers",
    ),
    "ended": (status.HTTP_409_CONFLICT, "The other server ended this link: link it again"),
    "disabled": (status.HTTP_403_FORBIDDEN, "Linking other servers is off on this server"),
    "host_not_allowed": (
        status.HTTP_403_FORBIDDEN,
        "The admin of this server does not allow linking that server",
    ),
    "address_invalid": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "Write the address of the other server, such as https://syna.example.org",
    ),
    "itself": (status.HTTP_422_UNPROCESSABLE_CONTENT, "That is the address of this server"),
    "too_many_servers": (
        status.HTTP_409_CONFLICT,
        f"A person can link up to {MAX_SERVERS} servers",
    ),
    "read_only": (status.HTTP_403_FORBIDDEN, "You linked this server for reading only"),
    "not_offered": (status.HTTP_409_CONFLICT, "The other server does not offer this"),
    "not_available": (
        status.HTTP_409_CONFLICT,
        "Linking needs this server to have a public address on https",
    ),
}


def failure(reason: str) -> ApiError:
    """The refusal for a reason, with the code ``linked.<reason>``."""
    code, detail = _FAILURES[reason]
    return ApiError(code, f"linked.{reason}", detail)


def not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "linked.not_found", "Linked server not found")


# --- Addresses ----------------------------------------------------------------


def origin_of(address: str) -> str:
    """The origin of the address a person typed, whatever page of that server it leads to."""
    typed = address.strip()
    if "://" not in typed:
        typed = f"https://{typed}"
    try:
        parts = urlsplit(typed)
        if parts.username or parts.password or parts.scheme.lower() not in ("https", "http"):
            raise failure("address_invalid")
        origin = syna_oauth.canonical_url(f"{parts.scheme}://{parts.netloc}")
    except ValueError:
        origin = None
    if origin is None or len(origin) > 300:
        raise failure("address_invalid")
    if origin == syna_oauth.issuer():
        raise failure("itself")
    return origin


def host_of(origin: str) -> str:
    return (urlsplit(origin).hostname or "").lower()


def permitted(settings: InstanceSettings, origin: str) -> bool:
    """Whether the admin lets people link this server."""
    if settings.linking == "hosts":
        return host_of(origin) in settings.linking_hosts
    return settings.linking == "everyone"


async def ensure_permitted(session: AsyncSession, origin: str) -> None:
    settings = await instance_settings.get_settings(session)
    if settings.linking == "off":
        raise failure("disabled")
    if not permitted(settings, origin):
        raise failure("host_not_allowed")


# --- What the other server says of itself -------------------------------------


def _one_line(value: str) -> str:
    """Text to keep and show on one line: a control character is refused, also the one the
    database cannot store."""
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError("Control characters are not text")
    return value


type _Line = Annotated[str, AfterValidator(_one_line)]


class _Hello(BaseModel):
    product: Literal["syna"]
    issuer: str
    protocol: int = Field(ge=1, le=10_000)
    oldest_protocol: int = Field(ge=1, le=10_000)
    abilities: list[_Line] = Field(max_length=100)


class _Me(_Hello):
    name: _Line
    email: _Line
    read_only: bool


def _parsed[T: BaseModel](kind: type[T], body: Any) -> T:
    try:
        return TypeAdapter(kind).validate_python(body)
    except ValidationError:
        raise LinkFailure("invalid") from None


def _known(abilities: Collection[str]) -> list[str]:
    return [name for name in abilities if len(name) <= 40][:100]


def _compatible(hello: _Hello) -> None:
    if hello.protocol < OLDEST_PROTOCOL:
        raise failure("older")
    if hello.oldest_protocol > PROTOCOL:
        raise failure("newer")


async def _greet(origin: str) -> None:
    """Whether there is a Syna at that address which speaks with this one and accepts links."""
    answer = await client.call(origin, "GET", HELLO_PATH)
    if answer.status in (403, 404):
        raise failure("not_accepting")
    if answer.status != 200:
        raise LinkFailure("unreachable" if answer.status >= 500 else "invalid")
    hello = _parsed(_Hello, answer.body)
    # The tokens are for the server that answers to this very address.
    if hello.issuer != origin:
        raise LinkFailure("invalid")
    _compatible(hello)


# --- Linking ------------------------------------------------------------------


def _callback_url() -> str:
    return syna_oauth.issuer() + LINK_CALLBACK_PATH


async def begin(
    session: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID, address: str
) -> str:
    """Start linking from this browser session: the page of the other server to go to."""
    if not syna_oauth.available():
        raise failure("not_available")
    origin = origin_of(address)
    await ensure_permitted(session, origin)
    linked = await session.scalar(
        select(func.count()).where(LinkedServer.user_id == user_id, LinkedServer.origin != origin)
    )
    if (linked or 0) >= MAX_SERVERS:
        raise failure("too_many_servers")
    await session.commit()
    await _greet(origin)
    registered = await client.call(
        origin,
        "POST",
        REGISTER_PATH,
        body={
            "client_name": f"Syna at {host_of(syna_oauth.issuer())}",
            "redirect_uris": [_callback_url()],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": LINK_SCOPE,
        },
    )
    if registered.status not in (200, 201) or not isinstance(registered.body, dict):
        raise LinkFailure("unreachable" if registered.status >= 429 else "invalid")
    client_id = registered.body.get("client_id")
    if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{1,64}", client_id):
        raise LinkFailure("invalid")

    await session.execute(
        delete(LinkedServerAttempt).where(LinkedServerAttempt.expires_at < func.now())
    )
    recent = (
        select(LinkedServerAttempt.id)
        .where(LinkedServerAttempt.user_id == user_id)
        .order_by(LinkedServerAttempt.created_at.desc())
        .limit(ATTEMPTS_PER_PERSON - 1)
    )
    await session.execute(
        delete(LinkedServerAttempt).where(
            LinkedServerAttempt.user_id == user_id, LinkedServerAttempt.id.not_in(recent)
        )
    )
    state, verifier = new_token(), new_pkce_verifier()
    session.add(
        LinkedServerAttempt(
            user_id=user_id,
            session_id=session_id,
            origin=origin,
            client_id=client_id,
            state_hash=hash_token(state),
            verifier=crypto.encrypt(verifier),
            expires_at=datetime.now(UTC) + ATTEMPT_LIFETIME,
        )
    )
    await session.flush()
    return f"{origin}{AUTHORIZE_PATH}?" + urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": _callback_url(),
            "scope": LINK_SCOPE,
            "resource": f"{origin}/api/v1",
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
    )


@dataclass(frozen=True, slots=True)
class Attempt:
    origin: str
    client_id: str
    verifier: str


async def take_attempt(
    session: AsyncSession, state: str | None, user_id: uuid.UUID, session_id: uuid.UUID
) -> Attempt | None:
    """The attempt ``state`` names, started in this very session and not expired: deleted, so
    that nothing uses it twice."""
    if not state:
        return None
    row = (
        await session.execute(
            delete(LinkedServerAttempt)
            .where(
                LinkedServerAttempt.state_hash == hash_token(state),
                LinkedServerAttempt.user_id == user_id,
                LinkedServerAttempt.session_id == session_id,
                LinkedServerAttempt.expires_at > func.now(),
            )
            .returning(
                LinkedServerAttempt.origin,
                LinkedServerAttempt.client_id,
                LinkedServerAttempt.verifier,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    try:
        return Attempt(row.origin, row.client_id, crypto.decrypt(row.verifier))
    except crypto.DecryptionError:
        return None


@dataclass(frozen=True, slots=True)
class _Tokens:
    access: str
    refresh: str
    expires_at: datetime


def _is_token(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and re.fullmatch(r"[\x21-\x7e]{16,512}", value) is not None


def _tokens(answer: Answer) -> _Tokens:
    body = answer.body if isinstance(answer.body, dict) else {}
    access, refresh = body.get("access_token"), body.get("refresh_token")
    lifetime = body.get("expires_in")
    if (
        answer.status != 200
        or not _is_token(access)
        or not _is_token(refresh)
        or body.get("scope") != LINK_SCOPE
        or not isinstance(lifetime, int)
    ):
        raise LinkFailure("invalid")
    seconds = min(max(lifetime, 0), 24 * 3600)
    return _Tokens(access, refresh, datetime.now(UTC) + timedelta(seconds=seconds))


def _oauth_error(answer: Answer) -> str | None:
    """What a server that speaks OAuth says went wrong (RFC 6749 5.2); None for any other
    refusal, such as that of a proxy in front of it."""
    if answer.status not in (400, 401) or not isinstance(answer.body, dict):
        return None
    error = answer.body.get("error")
    return error if isinstance(error, str) else None


async def complete(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    attempt: Attempt,
    code: str,
) -> LinkedServer:
    """Exchange the code and keep the link, for a person still signed in and still allowed.

    Commits: once that server has given its tokens, they are kept or given back."""
    await ensure_permitted(session, attempt.origin)
    await session.commit()
    answer = await client.call(
        attempt.origin,
        "POST",
        TOKEN_PATH,
        form={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _callback_url(),
            "client_id": attempt.client_id,
            "code_verifier": attempt.verifier,
            "resource": f"{attempt.origin}/api/v1",
        },
    )
    try:
        server = await _keep(session, user_id, session_id, attempt, _tokens(answer))
        await session.commit()
    except Exception:
        await session.rollback()
        given = answer.body.get("refresh_token") if isinstance(answer.body, dict) else None
        if _is_token(given):
            await give_back(session, attempt.origin, attempt.client_id, crypto.encrypt(given))
            await session.commit()
        raise
    return server


async def _keep(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    attempt: Attempt,
    tokens: _Tokens,
) -> LinkedServer:
    answer = await client.call(attempt.origin, "GET", ME_PATH, token=tokens.access)
    if answer.status != 200:
        raise LinkFailure("invalid")
    me = _parsed(_Me, answer.body)
    _compatible(me)
    # Read again now: the other server took its time, and what ends links takes this lock.
    active = await session.scalar(
        select(User.is_active).where(User.id == user_id).with_for_update()
    )
    signed_in = await principal_of_session(session, session_id, lock=True)
    if not active or signed_in is None or signed_in.user_id != user_id:
        raise failure("ended")
    await ensure_permitted(session, attempt.origin)
    previous = await session.scalar(
        select(LinkedServer)
        .where(LinkedServer.user_id == user_id, LinkedServer.origin == attempt.origin)
        .with_for_update()
    )
    if previous is not None and previous.refresh_token is not None:
        await give_back(session, previous.origin, previous.client_id, previous.refresh_token)
    server = previous or LinkedServer(
        user_id=user_id, origin=attempt.origin, name=urlsplit(attempt.origin).netloc[:80]
    )
    server.client_id = attempt.client_id
    server.access_token = crypto.encrypt(tokens.access)
    server.refresh_token = crypto.encrypt(tokens.refresh)
    server.access_expires_at = tokens.expires_at
    server.renewing_until = None
    server.read_only = me.read_only
    server.account_name = me.name[:200]
    server.account_email = me.email[:320]
    server.protocol = me.protocol
    server.abilities = _known(me.abilities)
    server.ended_at = None
    session.add(server)
    await session.flush()
    await _record(session, "linked_server.link", server, read_only=me.read_only)
    return server


async def _record(
    session: AsyncSession, action: str, server: LinkedServer, **metadata: Any
) -> None:
    await events.emit(
        session,
        action,
        actor_user_id=server.user_id,
        target_type="linked_server",
        target_id=server.id,
        metadata={"server": server.origin, **metadata},
    )


# --- Using a link -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Link:
    """A link a request may use: whose it is and what it is for were checked."""

    id: uuid.UUID
    user_id: uuid.UUID
    origin: str
    read_only: bool
    abilities: frozenset[str]


async def list_servers(session: AsyncSession, user_id: uuid.UUID) -> list[LinkedServer]:
    rows = await session.scalars(
        select(LinkedServer)
        .where(LinkedServer.user_id == user_id)
        .order_by(func.lower(LinkedServer.name), LinkedServer.id)
    )
    return list(rows)


async def own_server(
    session: AsyncSession, user_id: uuid.UUID, server_id: uuid.UUID, *, lock: bool = False
) -> LinkedServer:
    """A linked server of this person: anyone else's does not exist."""
    query = select(LinkedServer).where(
        LinkedServer.id == server_id, LinkedServer.user_id == user_id
    )
    server = await session.scalar(query.with_for_update() if lock else query)
    if server is None:
        raise not_found()
    return server


async def open_link(session: AsyncSession, user_id: uuid.UUID, server_id: uuid.UUID) -> Link:
    """The link behind a request, checked now. Lets go of the database connection."""
    server = await own_server(session, user_id, server_id)
    await ensure_permitted(session, server.origin)
    if server.ended_at is not None:
        raise failure("ended")
    link = Link(server.id, user_id, server.origin, server.read_only, frozenset(server.abilities))
    await session.commit()
    return link


_running: set[asyncio.Task] = set()


async def _unbroken[T](work: Coroutine[Any, Any, T]) -> T:
    """Finish ``work`` also when the request that asked for it goes away: a refresh token is
    spent as soon as it is sent."""
    task = asyncio.create_task(work)
    _running.add(task)
    task.add_done_callback(_running.discard)
    return await asyncio.shield(task)


def _plain(stored: str) -> str:
    try:
        return crypto.decrypt(stored)
    except crypto.DecryptionError:
        raise failure("ended") from None


async def access_token(link: Link, *, refused: str | None = None) -> str:
    """The access token to use now, renewed when it is about to end or was ``refused``. One
    process renews it, whichever comes first; the requests of all of them wait for it."""
    until = asyncio.get_running_loop().time() + WAIT_AT_MOST
    while (token := await _unbroken(_current(link, refused))) is None:
        if asyncio.get_running_loop().time() > until:
            raise LinkFailure("slow")
        await asyncio.sleep(LOOK_AGAIN)
    return token


async def _current(link: Link, refused: str | None) -> str | None:
    """The token stored, or a new one; None while somebody else renews it."""
    async with SessionLocal() as session:
        server = await session.get(LinkedServer, link.id, with_for_update=True)
        if server is None:
            raise not_found()
        if server.access_token is None or server.refresh_token is None:
            raise failure("ended")
        now = datetime.now(UTC)
        token = _plain(server.access_token)
        if token != refused and server.access_expires_at - now > RENEW_BEFORE:
            return token
        if server.renewing_until is not None and server.renewing_until > now:
            return None
        turn = server.renewing_until = now + RENEWAL
        client_id, refresh = server.client_id, server.refresh_token
        await session.commit()
    try:
        return await _renew(link, client_id, refresh)
    finally:
        async with SessionLocal() as session:
            await session.execute(
                update(LinkedServer)
                .where(LinkedServer.id == link.id, LinkedServer.renewing_until == turn)
                .values(renewing_until=None)
            )
            await session.commit()


async def _renew(link: Link, client_id: str, refresh: str) -> str:
    answer = await client.call(
        link.origin,
        "POST",
        TOKEN_PATH,
        form={
            "grant_type": "refresh_token",
            "refresh_token": _plain(refresh),
            "client_id": client_id,
            "resource": f"{link.origin}/api/v1",
        },
    )
    if _oauth_error(answer) in ("invalid_grant", "invalid_client"):
        await _end(link, client_id, refresh)
        raise failure("ended")
    if answer.status != 200:
        # Not a word on the link: it is tried again the next time.
        raise LinkFailure("invalid" if 400 <= answer.status < 429 else "unreachable")
    tokens = _tokens(answer)
    async with SessionLocal() as session:
        kept = await session.execute(
            update(LinkedServer)
            .where(LinkedServer.id == link.id, LinkedServer.refresh_token == refresh)
            .values(
                access_token=crypto.encrypt(tokens.access),
                refresh_token=crypto.encrypt(tokens.refresh),
                access_expires_at=tokens.expires_at,
            )
        )
        await session.commit()
    if kept.rowcount == 0:
        # Ended meanwhile: giving back the token of before ends these too.
        raise failure("ended")
    return tokens.access


async def _end(link: Link, client_id: str, refresh: str) -> None:
    """The other server ended the link: forget its tokens, keep its name for the person."""
    async with SessionLocal() as session:
        server = await session.scalar(
            select(LinkedServer)
            .where(LinkedServer.id == link.id, LinkedServer.refresh_token == refresh)
            .with_for_update()
        )
        if server is None:
            return
        # Should anything of it be left there, it ends too.
        await give_back(session, link.origin, client_id, refresh)
        server.access_token = server.refresh_token = None
        server.ended_at = datetime.now(UTC)
        await _record(session, "linked_server.end", server)
        await session.commit()


async def ask[T](
    link: Link,
    ability: str,
    method: Literal["GET", "POST", "PATCH"],
    path: str,
    build: Callable[[Any], T],
    *,
    params: dict[str, str | int | bool] | None = None,
    body: Any = None,
    limit: int | None = None,
) -> T:
    """One call to the linked server, for its person: what ``build`` makes of its JSON.

    What it refuses is refused here with its status and ``linked.refused``: its code goes in
    ``params``, for the screen to explain, and none of its words."""
    ensure_offered(link, ability, writes=method != "GET")

    async def call(token: str) -> Answer:
        return await client.call(
            link.origin, method, path, token=token, params=params, body=body,
            build=build, limit=limit, owner=link.user_id,
        )  # fmt: skip

    token = await access_token(link)
    answer = await call(token)
    if answer.status == 401:
        answer = await call(await access_token(link, refused=token))
    if 200 <= answer.status < 300:
        return answer.body
    raise refusal(answer.status, answer.body)


def ensure_offered(link: Link, ability: str, *, writes: bool = False) -> None:
    if ability not in link.abilities:
        raise failure("not_offered")
    if writes and link.read_only:
        raise failure("read_only")


_CODE = re.compile(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,60}")


def refusal(code: int, body: Any = None) -> ApiError | LinkFailure:
    # Also 401, with a token just renewed: something in front of it refuses, not the link.
    if code not in (403, 404, 409, 413, 422, 429):
        return LinkFailure("unreachable" if code >= 500 else "invalid")
    reason = body.get("code") if isinstance(body, dict) else None
    known = isinstance(reason, str) and _CODE.fullmatch(reason) is not None
    return ApiError(
        code,
        "linked.refused",
        "The other server refused this",
        params={"reason": reason if known else None},
    )


async def check(session: AsyncSession, user_id: uuid.UUID, link: Link) -> LinkedServer:
    """Ask the server how it is and keep what it says of itself."""
    token = await access_token(link)
    answer = await client.call(link.origin, "GET", ME_PATH, token=token)
    if answer.status == 401:
        token = await access_token(link, refused=token)
        answer = await client.call(link.origin, "GET", ME_PATH, token=token)
    if answer.status != 200:
        raise refusal(answer.status, answer.body)
    me = _parsed(_Me, answer.body)
    _compatible(me)
    server = await own_server(session, user_id, link.id, lock=True)
    server.read_only = me.read_only
    server.account_name = me.name[:200]
    server.account_email = me.email[:320]
    server.protocol = me.protocol
    server.abilities = _known(me.abilities)
    await session.flush()
    return server


# --- Ending links -------------------------------------------------------------


async def give_back(session: AsyncSession, origin: str, client_id: str, refresh: str) -> uuid.UUID:
    """Tell the other server, as soon as this commits, that a grant is no longer used."""
    from syna.linked.tasks import revoke_linked_grant

    row = LinkedServerRevocation(origin=origin, client_id=client_id, refresh_token=refresh)
    session.add(row)
    await session.flush()
    await jobs.enqueue(session, revoke_linked_grant, revocation_id=row.id)
    return row.id


async def unlink(
    session: AsyncSession, server: LinkedServer, *, reason: str | None = None
) -> uuid.UUID | None:
    """End a link here and now. Returns what has to be told to the other server, if anything."""
    revocation = None
    if server.refresh_token is not None:
        revocation = await give_back(session, server.origin, server.client_id, server.refresh_token)
    await _record(session, "linked_server.unlink", server, **({"reason": reason} if reason else {}))
    await session.delete(server)
    await session.flush()
    return revocation


async def settle(revocation_id: uuid.UUID) -> bool:
    """Give a grant back to its server: whether that is done, now or before."""
    async with SessionLocal() as session:
        row = await session.scalar(
            select(LinkedServerRevocation)
            .where(LinkedServerRevocation.id == revocation_id)
            .with_for_update()
        )
        if row is None:
            return True
        # Counted before asking: the next attempt waits longer, whatever happens to this one.
        row.attempts += 1
        row.next_attempt_at = datetime.now(UTC) + min(
            RETRY_AFTER * 2 ** min(row.attempts - 1, 10), RETRY_AT_MOST
        )
        origin, client_id, stored = row.origin, row.client_id, row.refresh_token
        # The grant ends by itself when it is not renewed for this long.
        expired = row.created_at < datetime.now(UTC) - REFRESH_IDLE_LIFETIME
        await session.commit()
    done = expired
    if not expired:
        try:
            answer = await client.call(
                origin,
                "POST",
                REVOKE_PATH,
                form={"token": crypto.decrypt(stored), "client_id": client_id},
            )
            # It no longer knows this server at all. Any other 401 is of something in front
            # of it, and says nothing of the grant.
            done = answer.status == 200 or _oauth_error(answer) == "invalid_client"
        except LinkFailure:
            done = False
        except crypto.DecryptionError:
            done = True
    if done:
        async with SessionLocal() as session:
            await session.execute(
                delete(LinkedServerRevocation).where(LinkedServerRevocation.id == revocation_id)
            )
            await session.commit()
    return done


async def end_links_of(session: AsyncSession, user_id: uuid.UUID, reason: str) -> None:
    """End every link of a person: those they made from here, and those made to here."""
    await session.execute(delete(LinkedServerAttempt).where(LinkedServerAttempt.user_id == user_id))
    servers = await session.scalars(
        select(LinkedServer).where(LinkedServer.user_id == user_id).with_for_update()
    )
    for server in list(servers):
        await unlink(session, server, reason=reason)
    from syna.linked.accepting import end_grants

    await end_grants(session, user_id)


async def _on_account_change(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is not None and event.outcome == "success":
        await end_links_of(session, uuid.UUID(str(event.target_id)), event.action)


async def _on_settings_change(session: AsyncSession, event: events.Event) -> None:
    """What the admin no longer allows ends, and does not come back with the switch."""
    changes = event.metadata.get("changes") or {}
    if not changes.keys() & {"linking", "linking_hosts", "accept_links"}:
        return
    settings = await instance_settings.get_settings(session)
    servers = await session.scalars(select(LinkedServer).with_for_update())
    for server in list(servers):
        if not permitted(settings, server.origin):
            await unlink(session, server, reason="instance.change_settings")
    if not settings.accept_links:
        from syna.linked.accepting import end_grants

        await end_grants(session)


events.subscribe(
    _on_account_change,
    actions=[
        "user.change_password",
        "user.set_password",
        "user.reset_password",
        "user.deactivate",
        # What a person does, or an operator for them, when a device or an account is no
        # longer safe: a link made from it would outlive it.
        "session.end_others",
        "user.reset_two_step",
        "user.remove_passkeys",
    ],
)
events.subscribe(_on_settings_change, actions=["instance.change_settings"])
