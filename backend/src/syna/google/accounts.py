"""Connecting, using and disconnecting the Google account of a person.

Functions add and flush; the caller commits. See ``syna.google`` for the flow.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events
from syna.auth.models import User
from syna.auth.oidc import new_pkce_verifier
from syna.auth.principal import principal_of_session
from syna.auth.sso import app_url
from syna.config import get_settings
from syna.google import configured, oauth
from syna.google.models import GoogleAccount, GoogleConnectAttempt, GoogleRevocation

CALLBACK_PATH = "/api/v1/google/callback"
ATTEMPT_LIFETIME = timedelta(minutes=10)
# Connections a person may have started at once (tabs, retries); older ones are let go.
ATTEMPTS_PER_PERSON = 5
# Where the person connects and disconnects their account.
DEFAULT_NEXT = "/settings/you/profile"

GoogleError = oauth.GoogleError


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + CALLBACK_PATH


def return_url(next_path: str | None, **params: str) -> str:
    """A path of the app to land on, never another site, telling it how connecting went."""
    url = app_url(next_path or DEFAULT_NEXT)
    url, _, fragment = url.partition("#")
    url += ("&" if "?" in url else "?") + urlencode(params)
    return url + ("#" + fragment if fragment else "")


# --- Connecting ---------------------------------------------------------------


def _state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


async def begin(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    scopes: list[str],
    next_path: str | None,
) -> str:
    """Start connecting in this browser session: the authorization URL at Google."""
    if not configured():
        raise GoogleError("google.not_configured", "Google sign-in is not set up on this server")
    await session.execute(
        delete(GoogleConnectAttempt).where(GoogleConnectAttempt.expires_at < func.now())
    )
    recent = (
        select(GoogleConnectAttempt.id)
        .where(GoogleConnectAttempt.user_id == user_id)
        .order_by(GoogleConnectAttempt.created_at.desc())
        .limit(ATTEMPTS_PER_PERSON - 1)
    )
    await session.execute(
        delete(GoogleConnectAttempt).where(
            GoogleConnectAttempt.user_id == user_id, GoogleConnectAttempt.id.not_in(recent)
        )
    )
    state, verifier = secrets.token_urlsafe(32), new_pkce_verifier()
    scopes = list(dict.fromkeys(scopes))
    session.add(
        GoogleConnectAttempt(
            user_id=user_id,
            session_id=session_id,
            state_hash=_state_hash(state),
            verifier=crypto.encrypt(verifier),
            scopes=scopes,
            next_path=next_path,
            expires_at=datetime.now(UTC) + ATTEMPT_LIFETIME,
        )
    )
    await session.flush()
    return oauth.authorization_url(
        redirect_uri=redirect_uri(),
        scopes=[*oauth.IDENTITY_SCOPES, *scopes],
        state=state,
        verifier=verifier,
    )


@dataclass(frozen=True)
class Attempt:
    """A connection back from Google, taken out of the attempts."""

    scopes: list[str]
    verifier: str
    next_path: str | None


async def take_attempt(
    session: AsyncSession,
    state: str | None,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> Attempt | None:
    """The attempt ``state`` names, deleted so that no other callback uses it: one started
    in this very session, not expired. Any other leaves the attempts as they are."""
    if not state or user_id is None or session_id is None:
        return None
    row = (
        await session.execute(
            delete(GoogleConnectAttempt)
            .where(
                GoogleConnectAttempt.state_hash == _state_hash(state),
                GoogleConnectAttempt.user_id == user_id,
                GoogleConnectAttempt.session_id == session_id,
                GoogleConnectAttempt.expires_at > func.now(),
            )
            .returning(
                GoogleConnectAttempt.scopes,
                GoogleConnectAttempt.verifier,
                GoogleConnectAttempt.next_path,
            )
        )
    ).first()
    if row is None:
        return None
    try:
        verifier = crypto.decrypt(row.verifier)
    except crypto.DecryptionError:
        return None
    return Attempt(scopes=list(row.scopes), verifier=verifier, next_path=row.next_path)


async def lock_person(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Lock the account of the person until the transaction ends, whether or not a Google
    account is connected: connecting, disconnecting and deactivating change the grant one at
    a time, and a call that uses it holds the account share-locked
    (``syna.messaging.access.lock_person``) until its meeting exists. Whether the account is
    active."""
    active = await session.scalar(
        select(User.is_active).where(User.id == user_id).with_for_update()
    )
    return bool(active)


async def complete(
    session: AsyncSession,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    attempt: Attempt,
    code: str,
) -> GoogleAccount:
    """Exchange the code and store the grant, which must hold every scope asked for, those
    naming the account included, for a person still active in a session still open."""
    started = await session.scalar(select(func.clock_timestamp()))
    try:
        grant = await oauth.exchange_code(
            code=code, redirect_uri=redirect_uri(), verifier=attempt.verifier
        )
    except oauth.RejectedGrant as rejected:
        # Given back as any grant refused, under the same locks; a Google account the id
        # token does not name is found out first, by the periodic task.
        await lock_person(session, user_id)
        client = oauth.client_id()
        if rejected.subject is None:
            session.add(
                GoogleRevocation(
                    subject=None,
                    client_id=client,
                    project=oauth.project_of(client),
                    user_id=user_id,
                    refresh_token=crypto.encrypt(rejected.refresh_token),
                )
            )
            await session.flush()
        else:
            await release(session, user_id, client, rejected.subject, rejected.refresh_token)
        raise GoogleError(rejected.code, rejected.detail) from None
    # Google answered while nothing was locked: whatever happened meanwhile is read again,
    # the session by the clock and held until the grant is stored, so a sign-out waits.
    signed_in = False
    if await lock_person(session, user_id):
        principal = await principal_of_session(session, session_id, lock=True)
        signed_in = principal is not None and principal.user_id == user_id
    refusal = None
    requested = oauth.scope_set([*oauth.IDENTITY_SCOPES, *attempt.scopes])
    granted = oauth.scope_set(grant.scopes)
    if not signed_in:
        refusal = GoogleError(
            "google.invalid_state", "This connection expired or was started elsewhere: try again"
        )
    elif not requested <= granted:
        refusal = GoogleError(
            "google.scope_denied", "Allow every permission Google asks about to connect"
        )
    elif not granted <= requested:
        # More than Syna asked for: it keeps no access beyond what it says it uses.
        refusal = GoogleError(
            "google.scope_unexpected", "Google granted more than Syna asked for: try again"
        )
    client = oauth.client_id()
    project = oauth.project_of(client)
    if refusal is not None:
        # Given back, unless someone in Syna keeps a grant of the same Google account, which
        # revoking would end too: the person reconnecting with fewer permissions keeps theirs.
        await release(session, user_id, client, grant.subject, grant.refresh_token)
        raise refusal
    previous = await get_account(session, user_id)
    held = [(project, grant.subject)]
    if previous is not None:
        held.append((previous.project, previous.subject))
    # Grants of accounts still unknown are revoked only while none is kept in the project.
    await _lock_project(session, project, shared=True)
    await _lock_subjects(session, held)
    ended = await session.scalar(
        select(GoogleRevocation.id)
        .where(
            GoogleRevocation.project == project,
            or_(GoogleRevocation.subject == grant.subject, GoogleRevocation.subject.is_(None)),
            GoogleRevocation.revoked_at >= started,
        )
        .limit(1)
    )
    if ended is not None:
        # Revoked at Google while this connection was under way, or a grant of an account
        # never known was: the new token may have ended with it, unless Google issued it
        # after. Given back all the same, as any grant refused.
        await release(session, user_id, client, grant.subject, grant.refresh_token)
        raise GoogleError("google.refused", "Google ended this connection meanwhile: try again")
    if await principal_of_session(session, session_id, lock=True) is None:
        # The session ended by the clock while the Google accounts were waited for.
        await release(session, user_id, client, grant.subject, grant.refresh_token)
        raise GoogleError(
            "google.invalid_state", "This connection expired or was started elsewhere: try again"
        )
    # Consenting again outweighs giving the grant up: revoking it later would end this one.
    # Only in the same project: a grant of another one stays to be revoked.
    await session.execute(
        delete(GoogleRevocation).where(
            GoogleRevocation.project == project,
            GoogleRevocation.subject == grant.subject,
            GoogleRevocation.revoked_at.is_(None),
        )
    )
    values = {
        "subject": grant.subject,
        "client_id": client,
        "project": project,
        "email": grant.email,
        "scopes": grant.scopes,
        "refresh_token": crypto.encrypt(grant.refresh_token),
    }
    statement = insert(GoogleAccount).values(user_id=user_id, **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[GoogleAccount.user_id], set_={**values, "updated_at": func.now()}
        )
    )
    if previous is not None and (previous.project, previous.subject) != (project, grant.subject):
        # Another grant takes its place: the earlier one is no longer of use.
        await release(
            session,
            user_id,
            previous.client_id,
            previous.subject,
            _decrypted(previous.refresh_token),
        )
    await events.emit(
        session,
        "google_account.connect",
        target_type="user",
        target_id=user_id,
        actor_user_id=user_id,
        metadata={"scopes": grant.scopes},
    )
    stored = await session.execute(
        select(GoogleAccount)
        .where(GoogleAccount.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return stored.scalar_one()


# --- Using it -------------------------------------------------------------------


async def get_account(session: AsyncSession, user_id: uuid.UUID) -> GoogleAccount | None:
    return await session.scalar(
        select(GoogleAccount)
        .where(GoogleAccount.user_id == user_id)
        .execution_options(populate_existing=True)
    )


async def account_with(
    session: AsyncSession, user_id: uuid.UUID, scope: str
) -> GoogleAccount | None:
    """The person's Google account when the instance can use it (its OAuth client is the
    one that issued the grant) and it granted ``scope``."""
    account = await get_account(session, user_id)
    return account if account is not None and usable(account) and scope in account.scopes else None


def usable(account: GoogleAccount) -> bool:
    """Whether the instance's OAuth client can use the grant now: Google refreshes a grant
    only for the client that issued it, even another client of the same project."""
    return configured() and account.client_id == oauth.client_id()


def _require_usable(account: GoogleAccount) -> None:
    if not usable(account):
        raise GoogleError(
            "google.other_client",
            "This connection was made with another Google sign-in of the server: connect again",
        )


async def access_token(account: GoogleAccount) -> str:
    _require_usable(account)
    return await oauth.access_token(crypto.decrypt(account.refresh_token))


def connector_credentials(account: GoogleAccount) -> tuple[dict[str, Any], dict[str, str]]:
    """The configuration and secrets of the ``oauth`` sign-in of the Google connectors
    (``syna_connector_google_common``) for this grant, with the client that issued it."""
    _require_usable(account)
    client_id, client_secret = oauth.client_credentials()
    return (
        {"auth": "oauth", "client_id": client_id},
        {"client_secret": client_secret, "refresh_token": crypto.decrypt(account.refresh_token)},
    )


# --- Disconnecting --------------------------------------------------------------

# What became of a grant given up: ``revoked`` (Google confirmed it), ``pending`` (tried
# again until Google confirms), ``shared`` (someone in Syna still keeps a grant of the same
# Google account, which revoking would end too) or ``abandoned`` (the stored token cannot be
# read, so nothing can revoke it).
Revocation = str
# A revocation Google does not confirm is tried again after this, then twice as long after
# each failure, up to once a day, until Google confirms or answers that the token is over.
RETRY_EVERY = timedelta(minutes=15)
RETRY_AT_MOST_EVERY = timedelta(days=1)
# After this long without a confirmation the audit log says so, once; the retries go on.
REVOCATION_OVERDUE_AFTER = timedelta(days=30)
# How long a confirmed revocation is remembered, for the connections under way at the time.
REVOCATION_KEPT_FOR = timedelta(days=1)


def _next_attempt(attempts: int) -> datetime:
    return datetime.now(UTC) + min(RETRY_EVERY * 2 ** min(attempts - 1, 10), RETRY_AT_MOST_EVERY)


def _decrypted(token: str) -> str | None:
    try:
        return crypto.decrypt(token)
    except crypto.DecryptionError:
        return None


def _subject_key(project: str, subject: str) -> str:
    return f"google:{project}:{subject}"


async def _lock_subject(session: AsyncSession, project: str, subject: str) -> None:
    """Grants of one Google account in one project are revoked and kept one at a time."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(_subject_key(project, subject), 0)))
    )


async def _lock_project(session: AsyncSession, project: str, *, shared: bool = False) -> None:
    """Storing a grant of the project (shared) and revoking one of a Google account never
    known (exclusive), one way at a time; taken before any Google account of the project."""
    lock = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock
    await session.execute(select(lock(func.hashtextextended(f"google:{project}", 0))))


async def _lock_subjects(session: AsyncSession, subjects: list[tuple[str, str]]) -> None:
    """Lock several Google accounts in one order, whoever takes them."""
    for key in sorted(set(subjects)):
        await _lock_subject(session, *key)


async def _shared(session: AsyncSession, project: str, subject: str | None) -> bool:
    """Whether someone in Syna keeps a grant of the Google account in the project; of any
    account in it when ``subject`` is unknown."""
    kept = select(GoogleAccount.id).where(GoogleAccount.project == project)
    if subject is not None:
        kept = kept.where(GoogleAccount.subject == subject)
    return await session.scalar(kept.limit(1)) is not None


async def release(
    session: AsyncSession,
    user_id: uuid.UUID | None,
    client_id: str,
    subject: str,
    refresh_token: str | None,
) -> Revocation:
    """Give up a grant the OAuth client ``client_id`` issued that Syna no longer keeps: revoke
    it at Google unless it is shared, and keep it for :func:`retry_revocations` when Google
    does not confirm."""
    project = oauth.project_of(client_id)
    await _lock_subject(session, project, subject)
    if await _shared(session, project, subject):
        return "shared"
    if refresh_token is None:
        # Unreadable with the key of the server: nothing can revoke it.
        return "abandoned"
    revoked = await oauth.revoke(refresh_token)
    session.add(
        GoogleRevocation(
            subject=subject,
            client_id=client_id,
            project=project,
            user_id=user_id,
            refresh_token=None if revoked else crypto.encrypt(refresh_token),
            attempts=1,
            revoked_at=func.clock_timestamp() if revoked else None,
            next_attempt_at=_next_attempt(1),
        )
    )
    await session.flush()
    return "revoked" if revoked else "pending"


async def _forget(session: AsyncSession, account: GoogleAccount, **metadata: str) -> Revocation:
    """Stop using the grant at once, then give it up at Google; the audit log says how that
    went."""
    await session.execute(delete(GoogleAccount).where(GoogleAccount.id == account.id))
    revocation = await release(
        session,
        account.user_id,
        account.client_id,
        account.subject,
        _decrypted(account.refresh_token),
    )
    await events.emit(
        session,
        "google_account.disconnect",
        target_type="user",
        target_id=account.user_id,
        metadata={"revocation": revocation, **metadata},
    )
    return revocation


async def disconnect(session: AsyncSession, user_id: uuid.UUID) -> Revocation | None:
    """Disconnect the person's Google account; what became of its grant. With none
    connected, ``pending`` while a grant they gave up is still being revoked, else None."""
    await lock_person(session, user_id)
    account = await get_account(session, user_id)
    if account is not None:
        return await _forget(session, account)
    pending = await session.scalar(
        select(GoogleRevocation.id)
        .where(GoogleRevocation.user_id == user_id, GoogleRevocation.revoked_at.is_(None))
        .limit(1)
    )
    return "pending" if pending is not None else None


async def _on_deactivate(session: AsyncSession, event: events.Event) -> None:
    """Deactivating an account ends its Google connection too."""
    if event.target_id is None:
        return
    # Deactivating locked the account already; a connection in flight waits for it, then
    # finds the account inactive.
    await lock_person(session, uuid.UUID(event.target_id))
    account = await get_account(session, uuid.UUID(event.target_id))
    if account is not None:
        await _forget(session, account, reason="deactivated")


events.subscribe(_on_deactivate, actions=["user.deactivate"])


async def retry_revocations(session: AsyncSession, *, limit: int = 100) -> int:
    """Try again the revocations Google has not confirmed that are due, one transaction
    each, and forget the confirmed ones once no connection can still be under way. How many
    were tried."""
    await session.execute(
        delete(GoogleRevocation).where(
            GoogleRevocation.revoked_at < func.now() - REVOCATION_KEPT_FOR
        )
    )
    await session.commit()
    pending = list(
        await session.scalars(
            select(GoogleRevocation.id)
            .where(
                GoogleRevocation.revoked_at.is_(None),
                GoogleRevocation.next_attempt_at <= func.now(),
            )
            .order_by(GoogleRevocation.next_attempt_at)
            .limit(limit)
        )
    )
    for revocation_id in pending:
        await _retry(session, revocation_id)
        await session.commit()
    return len(pending)


async def _retry(session: AsyncSession, revocation_id: uuid.UUID) -> None:
    pending = GoogleRevocation.id == revocation_id, GoogleRevocation.revoked_at.is_(None)
    owner = (
        await session.execute(
            select(
                GoogleRevocation.client_id,
                GoogleRevocation.project,
                GoogleRevocation.subject,
                GoogleRevocation.refresh_token,
            ).where(*pending)
        )
    ).first()
    if owner is None:
        return
    subject, over = owner.subject, False
    token = _decrypted(owner.refresh_token or "")
    # Only the client that issued a grant can refresh it: with any other, Google's refusal
    # says nothing about the grant, which is kept until its client is back.
    issuer = configured() and owner.client_id == oauth.client_id()
    if subject is None and token is not None and issuer:
        # Whose grant it is decides whether revoking it would end someone else's.
        try:
            subject = await oauth.subject_of_grant(token)
            over = subject is None
        except GoogleError:
            pass
    # The Google account first, then the row, as a connection cancelling it does. Still
    # unknown, the whole project: no grant is stored in it meanwhile.
    if subject is not None:
        await _lock_subject(session, owner.project, subject)
    elif not over:
        await _lock_project(session, owner.project)
    row = await session.scalar(
        select(GoogleRevocation)
        .where(*pending)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None or row.subject != owner.subject:
        # Cancelled, confirmed or resolved by another worker meanwhile.
        return
    row.subject = subject
    audit = {"target_type": "user", "target_id": row.user_id}
    shared = await _shared(session, row.project, subject)
    if subject is not None and shared:
        # The same Google account was connected again meanwhile: revoking would end it.
        await session.delete(row)
        await events.emit(
            session, "google_account.revoke", metadata={"revocation": "shared"}, **audit
        )
        return
    if token is None:
        # Unreadable with the key of the server: nothing can revoke it any more.
        await session.delete(row)
        await events.emit(
            session,
            "google_account.revoke",
            outcome="failure",
            metadata={"revocation": "abandoned", "attempts": row.attempts},
            **audit,
        )
        return
    row.attempts += 1
    # A grant Google no longer accepts is over already; one of an account still unknown
    # is revoked only while nobody in Syna keeps a grant in the project, since it may be
    # theirs.
    if over or (not shared and await oauth.revoke(token)):
        row.refresh_token = None
        row.revoked_at = func.clock_timestamp()
        await events.emit(
            session,
            "google_account.revoke",
            metadata={"revocation": "revoked", "attempts": row.attempts},
            **audit,
        )
        return
    # Kept with its token for as long as it takes: forgetting it would leave the grant on.
    row.next_attempt_at = _next_attempt(row.attempts)
    if row.overdue_at is None and row.created_at < datetime.now(UTC) - REVOCATION_OVERDUE_AFTER:
        row.overdue_at = func.clock_timestamp()
        await events.emit(
            session,
            "google_account.revoke",
            outcome="failure",
            metadata={"revocation": "overdue", "attempts": row.attempts},
            **audit,
        )
