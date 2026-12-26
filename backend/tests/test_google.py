"""Google accounts of people and Google Meet calls, against Google faked inside the tests."""

import asyncio
import base64
import hashlib
import logging
import secrets
import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_google_common import GoogleAuthConfig, GoogleAuthSecrets

from syna import crypto
from syna.auth.models import UserSession
from syna.config import get_settings
from syna.db import SessionLocal
from syna.google import accounts, meet, oauth
from syna.google.models import GoogleAccount, GoogleRevocation
from syna.messaging import calls, throttle
from syna.messaging.models import Conversation, ConversationMember, Message, NotifyLevel
from syna.ratelimit import RateLimiter

from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .messaging import create_channel, open_direct, post
from .migration_support import run_migration
from .test_guests import invite_guest

CLIENT_ID = "syna-test.apps.googleusercontent.com"
CLIENT_SECRET = "google-client-secret"
REDIRECT_URI = "http://localhost:5180/api/v1/google/callback"
MEET_LINK = "https://meet.google.com/abc-mnop-xyz"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
# A claim left out of the id token.
DROPPED = object()


def project_of(client_id: str) -> str:
    """The Google Cloud project of a client, as Google keeps its grants."""
    number, _, _ = client_id.partition("-")
    return number if number.isdigit() else client_id


class FakeGoogle:
    """Google's consent screen, token, revocation and Meet endpoints."""

    def __init__(self) -> None:
        self.grants: dict[str, dict[str, Any]] = {}
        # Refresh token -> the scopes it grants; revoked ones are removed.
        self.refresh_tokens: dict[str, list[str]] = {}
        self.access_tokens: set[str] = set()
        self.revoked: list[str] = []
        self.spaces: list[dict[str, Any]] = []
        self.meet_status = 200
        self.meet_reason: str | None = None
        self.meeting_uri = MEET_LINK
        self.requests: list[httpx.Request] = []
        # Claims the next id tokens are issued with, over the usual ones.
        self.id_token_claims: dict[str, Any] = {}
        self.held: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}
        # Refresh token -> the Google account it belongs to.
        self.subjects: dict[str, str] = {}
        # How the revocation endpoint answers instead, when set.
        self.revoke_answer: Response | type[Exception] | None = None
        # The OAuth clients of the instance, by id: their secrets.
        self.clients = {CLIENT_ID: CLIENT_SECRET}
        # Refresh token -> the Google Cloud project that issued it, and the client.
        self.projects: dict[str, str] = {}
        self.issuers: dict[str, str] = {}
        # Whether a refreshed access token comes with an id token, and how ``userinfo``
        # answers otherwise.
        self.refresh_id_token = True
        self.userinfo_status = 200
        # Access token -> the Google account it acts for.
        self.access_subjects: dict[str, str] = {}

    def consent(
        self,
        location: str,
        *,
        email: str = "nora@gmail.com",
        subject: str = "google-subject-1",
        drop: tuple[str, ...] = (),
        extra: tuple[str, ...] = (),
    ) -> tuple[str, str]:
        """The person allows Syna at Google: the code and state sent back."""
        parts = urlsplit(location)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == oauth.AUTHORIZATION_URL
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        assert query["client_id"] in self.clients
        assert query["redirect_uri"] == REDIRECT_URI
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        assert query["access_type"] == "offline"
        assert query["prompt"] == "consent"
        assert query["include_granted_scopes"] == "false"
        assert query["scope"].split() == ["openid", "email", meet.SCOPE]
        # Google answers ``email`` with its full address.
        asked = [EMAIL_SCOPE if scope == "email" else scope for scope in query["scope"].split()]
        granted = [*(scope for scope in asked if scope not in drop), *extra]
        code = secrets.token_urlsafe(12)
        self.grants[code] = {
            "challenge": query["code_challenge"],
            "scopes": granted,
            "email": email,
            "subject": subject,
        }
        return code, query["state"]

    def _form(self, request: httpx.Request) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}

    def _token(self, request: httpx.Request) -> Response:
        form = self._form(request)
        client_id = form.get("client_id", "")
        if client_id not in self.clients or form.get("client_secret") != self.clients[client_id]:
            return Response(401, json={"error": "invalid_client"})
        if form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") not in self.refresh_tokens:
                return Response(400, json={"error": "invalid_grant"})
            if self.issuers[form["refresh_token"]] != client_id:
                # A grant is refreshed only by the client that issued it, whatever its project.
                return Response(400, json={"error": "invalid_grant"})
            access = "ya29." + secrets.token_urlsafe(8)
            self.access_tokens.add(access)
            self.access_subjects[access] = self.subjects[form["refresh_token"]]
            answer = {"access_token": access, "expires_in": 3599}
            if self.refresh_id_token and "openid" in self.refresh_tokens[form["refresh_token"]]:
                # With every access token, an id token naming the account.
                answer["id_token"] = self._id_token(
                    client_id, self.subjects[form["refresh_token"]], "nora@gmail.com", {}
                )
            return Response(200, json=answer)
        grant = self.grants.pop(form.get("code", ""), None)
        if grant is None or form.get("redirect_uri") != REDIRECT_URI:
            return Response(400, json={"error": "invalid_grant"})
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        if base64.urlsafe_b64encode(digest).decode().rstrip("=") != grant["challenge"]:
            return Response(400, json={"error": "invalid_grant"})
        refresh = "1//" + secrets.token_urlsafe(16)
        self.refresh_tokens[refresh] = grant["scopes"]
        self.subjects[refresh] = grant["subject"]
        self.projects[refresh] = project_of(client_id)
        self.issuers[refresh] = client_id
        id_token = self._id_token(client_id, grant["subject"], grant["email"], self.id_token_claims)
        return Response(
            200,
            json={
                "access_token": "ya29.first",
                "expires_in": 3599,
                "refresh_token": refresh,
                "scope": " ".join(grant["scopes"]),
                "token_type": "Bearer",
                "id_token": id_token,
            },
        )

    def _id_token(self, client_id: str, subject: str, email: str, over: dict[str, Any]) -> str:
        claims = {
            "iss": "https://accounts.google.com",
            "aud": client_id,
            "sub": subject,
            "email": email,
            "email_verified": True,
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
            **over,
        }
        claims = {key: value for key, value in claims.items() if value is not DROPPED}
        return jwt.encode(claims, "not-checked-" * 4, algorithm="HS256")

    def _spaces(self, request: httpx.Request) -> Response:
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.access_tokens:
            return Response(401, json={"error": {"status": "UNAUTHENTICATED"}})
        if self.meet_status != 200:
            error: dict[str, Any] = {"code": self.meet_status, "status": "UNAVAILABLE"}
            if self.meet_reason:
                error["status"] = "PERMISSION_DENIED"
                error["details"] = [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": self.meet_reason,
                        "domain": "googleapis.com",
                    }
                ]
            return Response(self.meet_status, json={"error": error})
        space = {
            "name": f"spaces/{len(self.spaces)}",
            "meetingUri": self.meeting_uri,
            "meetingCode": "abc-mnop-xyz",
            "body": request.content.decode(),
        }
        self.spaces.append(space)
        return Response(200, json=space)

    def _revoke(self, request: httpx.Request) -> Response:
        if isinstance(self.revoke_answer, Response):
            return self.revoke_answer
        if self.revoke_answer is not None:
            raise self.revoke_answer("Google is down", request=request)
        token = self._form(request).get("token", "")
        self.revoked.append(token)
        if token not in self.refresh_tokens:
            return Response(400, json={"error": "invalid_token"})
        # Google ends the whole grant of the person for the project: every token of theirs.
        owner = (self.subjects[token], self.projects[token])
        for other in [
            key for key in self.subjects if (self.subjects[key], self.projects[key]) == owner
        ]:
            self.refresh_tokens.pop(other, None)
        return Response(200)

    def hold(self, endpoint: str) -> tuple[asyncio.Event, asyncio.Event]:
        """Keep the next requests to ``endpoint`` (``code`` exchanges or Meet ``spaces``)
        waiting: the first event is set when one arrives, the second lets them go on."""
        arrived, release = asyncio.Event(), asyncio.Event()
        self.held[endpoint] = (arrived, release)
        return arrived, release

    async def _wait(self, endpoint: str) -> None:
        if endpoint in self.held:
            arrived, release = self.held[endpoint]
            arrived.set()
            await release.wait()

    async def handler(self, request: httpx.Request) -> Response:
        self.requests.append(request)
        url = f"{request.url.scheme}://{request.url.host}{request.url.path}"
        if url == oauth.TOKEN_URL:
            response = self._token(request)
            if "grant_type=authorization_code" in request.content.decode():
                # Held once Google has issued the tokens, before they reach Syna.
                await self._wait("code")
            return response
        if url == oauth.REVOKE_URL:
            return self._revoke(request)
        if url == oauth.USERINFO_URL and request.method == "GET":
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            if self.userinfo_status != 200 or token not in self.access_subjects:
                return Response(self.userinfo_status if self.userinfo_status != 200 else 401)
            return Response(200, json={"sub": self.access_subjects[token]})
        if url == meet.SPACES_URL and request.method == "POST":
            await self._wait("spaces")
            return self._spaces(request)
        return Response(404)


@pytest.fixture
def unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    monkeypatch.setattr(get_settings(), "google_client_secret", None)


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    fake = FakeGoogle()
    monkeypatch.setattr(get_settings(), "google_client_id", CLIENT_ID)
    monkeypatch.setattr(get_settings(), "google_client_secret", SecretStr(CLIENT_SECRET))
    monkeypatch.setattr(oauth, "transport", httpx.MockTransport(fake.handler))
    return fake


def use_client(monkeypatch: pytest.MonkeyPatch, google: FakeGoogle, client_id: str) -> None:
    """The owner sets another OAuth client of Google for the instance."""
    google.clients[client_id] = CLIENT_SECRET
    monkeypatch.setattr(get_settings(), "google_client_id", client_id)


@pytest.fixture(autouse=True)
def _fresh_limits() -> None:
    calls.by_person.clear()
    calls.by_conversation.clear()


def landing(response: Response) -> tuple[str, dict[str, str]]:
    assert response.status_code == 302, response.text
    parts = urlsplit(response.headers["location"])
    assert f"{parts.scheme}://{parts.netloc}" == "http://localhost:5180"
    return parts.path, {key: values[0] for key, values in parse_qs(parts.query).items()}


async def begin(client: AsyncClient, next: str | None = None) -> str:
    """Start connecting: the URL at Google the browser goes to."""
    response = await client.post("/google/connect", json={"next": next})
    assert response.status_code == 200, response.text
    return response.json()["url"]


async def callback(client: AsyncClient, code: str, state: str) -> tuple[str, dict[str, str]]:
    return landing(await client.get("/google/callback", params={"code": code, "state": state}))


async def connect(actor: Actor, google: FakeGoogle, **consent: Any) -> dict[str, str]:
    code, state = google.consent(await begin(actor.client), **consent)
    path, query = landing(
        await actor.client.get("/google/callback", params={"code": code, "state": state})
    )
    assert path == "/settings/you/profile"
    return query


async def make_due(db: AsyncSession) -> None:
    """Bring the next attempt of every pending revocation to now."""
    await db.execute(
        update(GoogleRevocation)
        .where(GoogleRevocation.revoked_at.is_(None))
        .values(next_attempt_at=func.now() - timedelta(seconds=1))
    )
    await db.commit()


async def retry_due(db: AsyncSession) -> int:
    """The periodic task, once the pending revocations are due."""
    await make_due(db)
    return await accounts.retry_revocations(db)


async def account_of(actor: Actor) -> dict:
    response = await actor.client.get("/google/account")
    assert response.status_code == 200, response.text
    return response.json()


# --- Without a Google OAuth client ------------------------------------------------


@pytest.mark.usefixtures("unconfigured")
async def test_without_a_client_google_is_not_offered(world: World) -> None:
    instance = (await world.editor.client.get("/instance")).json()
    assert "google_sign_in" not in instance["capabilities"]
    response = await world.editor.client.post("/google/connect", json={})
    assert response.status_code == 409
    assert response.json()["code"] == "google.not_configured"
    assert (await account_of(world.editor))["connected"] is False
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"calls": "google_meet"}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "settings.google_not_configured"


# --- Connecting -----------------------------------------------------------------------


async def test_a_person_connects_their_google_account(
    api: Api, db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    instance = (await world.editor.client.get("/instance")).json()
    assert "google_sign_in" in instance["capabilities"]
    assert await connect(world.editor, google) == {"google": "connected"}
    account = await account_of(world.editor)
    assert account["connected"] is True
    assert account["email"] == "nora@gmail.com"
    assert account["meet"] is True
    assert meet.SCOPE in account["scopes"]
    # The refresh token is stored encrypted and never shown.
    [refresh] = google.refresh_tokens
    assert refresh not in str(account)
    stored = await db.scalar(select(GoogleAccount).where(GoogleAccount.user_id == world.editor.id))
    assert stored is not None
    assert stored.refresh_token != refresh
    assert crypto.decrypt(stored.refresh_token) == refresh
    [event] = await api.audit(world.owner, action="google_account.connect")
    assert event["metadata"]["scopes"] == stored.scopes
    assert refresh not in str(event)
    # Someone else has no account.
    assert (await account_of(world.viewer))["connected"] is False


async def test_connecting_lands_on_the_path_it_started_from(
    world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client, next="/w/acme/c/1?x=1"))
    path, query = await callback(world.editor.client, code, state)
    assert (path, query) == ("/w/acme/c/1", {"x": "1", "google": "connected"})
    # Never another site.
    code, state = google.consent(await begin(world.editor.client, next="//evil.example/x"))
    path, _ = await callback(world.editor.client, code, state)
    assert path == "/"


async def test_the_state_binds_the_connection_to_its_session(
    api: Api, world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client))
    refused = {"google_error": "google.invalid_state"}
    # Another state.
    assert await callback(world.editor.client, code, "x") == ("/settings/you/profile", refused)
    # Someone else's session.
    assert (await callback(world.viewer.client, code, state))[1] == refused
    # Another session of the same person.
    elsewhere = api.client()
    signed_in = await elsewhere.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert signed_in.status_code == 200, signed_in.text
    assert (await callback(elsewhere, code, state))[1] == refused
    # Signed out.
    assert (await callback(api.client(), code, state))[1] == refused
    assert google.refresh_tokens == {}
    # None of these used up the attempt: its own session still completes it.
    assert (await callback(world.editor.client, code, state))[1] == {"google": "connected"}
    assert (await account_of(world.viewer))["connected"] is False


async def test_each_tab_connects_with_its_own_attempt(world: World, google: FakeGoogle) -> None:
    first = google.consent(await begin(world.editor.client, next="/w/acme/c/1"))
    second = google.consent(await begin(world.editor.client, next="/w/acme/c/2"))
    # The tab started last comes back first; the other one is not affected by it.
    assert await callback(world.editor.client, *second) == ("/w/acme/c/2", {"google": "connected"})
    assert await callback(world.editor.client, *first) == ("/w/acme/c/1", {"google": "connected"})


async def test_a_code_coming_back_twice_is_used_once(world: World, google: FakeGoogle) -> None:
    code, state = google.consent(await begin(world.editor.client))
    assert (await callback(world.editor.client, code, state))[1] == {"google": "connected"}
    exchanges = len(google.requests)
    _, query = await callback(world.editor.client, code, state)
    assert query == {"google_error": "google.invalid_state"}
    assert len(google.requests) == exchanges


async def test_callbacks_at_the_same_time_use_the_attempt_once(
    world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client))
    results = await asyncio.gather(*(callback(world.editor.client, code, state) for _ in "ab"))
    assert sorted(query.get("google", "") for _, query in results) == ["", "connected"]
    tokens = [r for r in google.requests if r.url.path == "/token"]
    assert len(tokens) == 1


async def test_another_site_cannot_start_connecting(world: World, google: FakeGoogle) -> None:
    response = await world.editor.client.post(
        "/google/connect", json={}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "auth.cross_site_request"
    # A link or a page navigating there does nothing.
    assert (await world.editor.client.get("/google/connect")).status_code == 405


async def test_refusing_at_google_connects_nothing(world: World, google: FakeGoogle) -> None:
    _, state = google.consent(await begin(world.editor.client))
    _, query = landing(
        await world.editor.client.get(
            "/google/callback", params={"error": "access_denied", "state": state}
        )
    )
    assert query == {"google_error": "google.denied"}
    assert (await account_of(world.editor))["connected"] is False


@pytest.mark.parametrize("missing", ["openid", EMAIL_SCOPE, meet.SCOPE])
async def test_every_scope_asked_for_must_be_granted(
    world: World, google: FakeGoogle, missing: str
) -> None:
    assert await connect(world.editor, google, drop=(missing,)) == {
        "google_error": "google.scope_denied"
    }
    assert (await account_of(world.editor))["connected"] is False
    # What was granted is given back at once.
    assert len(google.revoked) == 1
    assert google.refresh_tokens == {}


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 3600},
        {"iat": int(time.time()) + 3600},
        {"exp": DROPPED},
        {"aud": "another-client"},
        {"iss": "https://evil.example"},
        {"email": DROPPED},
    ],
    ids=["expired", "future", "no-expiry", "audience", "issuer", "no-email"],
)
async def test_an_id_token_that_cannot_be_accepted_gives_the_grant_back(
    world: World, google: FakeGoogle, claims: dict[str, Any]
) -> None:
    google.id_token_claims = claims
    query = await connect(world.editor, google)
    assert query["google_error"] in ("google.unreachable", "google.email_missing")
    assert (await account_of(world.editor))["connected"] is False
    # The refresh token Google issued is revoked at once.
    assert len(google.revoked) == 1
    assert google.refresh_tokens == {}


async def test_an_id_token_refused_on_reconnecting_keeps_the_grant_of_its_account(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    [kept] = google.refresh_tokens
    google.id_token_claims = {"email": DROPPED}
    assert await connect(world.editor, google) == {"google_error": "google.email_missing"}
    # Revoking the token just issued would have ended the grant the person has.
    assert google.revoked == []
    assert kept in google.refresh_tokens
    assert (await account_of(world.editor))["connected"] is True
    assert (await start(world.editor, channel)).status_code == 201


async def test_an_id_token_refused_while_google_is_down_is_given_back_later(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    google.id_token_claims = {"email": DROPPED}
    google.revoke_answer = httpx.ReadTimeout
    assert await connect(world.editor, google) == {"google_error": "google.email_missing"}
    [issued] = google.refresh_tokens
    # Kept, encrypted, to be revoked once Google answers.
    pending = await db.scalar(select(GoogleRevocation))
    assert pending is not None
    assert crypto.decrypt(pending.refresh_token) == issued
    await db.rollback()
    google.revoke_answer = None
    assert await retry_due(db) == 1
    assert google.refresh_tokens == {}


@pytest.mark.parametrize("shared", [False, True], ids=["alone", "shared"])
async def test_an_id_token_naming_no_account_is_given_back_once_its_account_is_known(
    db: AsyncSession, world: World, google: FakeGoogle, shared: bool
) -> None:
    if shared:
        await connect(world.admin, google)
    google.id_token_claims = {"sub": DROPPED}
    assert (await connect(world.editor, google))["google_error"] == "google.unreachable"
    # Nothing is revoked before Google says whose grant it is.
    assert google.revoked == []
    pending = await db.scalar(select(GoogleRevocation))
    assert pending is not None
    assert pending.subject is None
    await db.rollback()
    assert await retry_due(db) == 1
    if shared:
        # The admin keeps a grant of the same account: revoking would end it.
        assert google.revoked == []
        assert await db.scalar(select(GoogleRevocation)) is None
        assert (await account_of(world.admin))["connected"] is True
    else:
        assert google.refresh_tokens == {}
        done = await db.scalar(select(GoogleRevocation))
        assert done is not None
        assert (done.subject, done.revoked_at is not None) == ("google-subject-1", True)


@pytest.mark.parametrize("shared", [False, True], ids=["alone", "shared"])
async def test_an_account_unknown_is_found_out_without_an_id_token(
    db: AsyncSession, world: World, google: FakeGoogle, shared: bool
) -> None:
    if shared:
        await connect(world.admin, google)
    google.id_token_claims = {"sub": DROPPED}
    assert (await connect(world.editor, google))["google_error"] == "google.unreachable"
    # Google may refresh a grant without an id token: the account is asked who it is.
    google.refresh_id_token = False
    assert await retry_due(db) == 1
    if shared:
        assert google.revoked == []
        assert await db.scalar(select(GoogleRevocation)) is None
        assert (await account_of(world.admin))["connected"] is True
    else:
        assert google.refresh_tokens == {}
        done = await db.scalar(select(GoogleRevocation))
        assert done is not None
        assert (done.subject, done.revoked_at is not None) == ("google-subject-1", True)


@pytest.mark.parametrize("kept", [False, True], ids=["nobody", "someone"])
async def test_an_account_never_known_is_revoked_while_nobody_keeps_a_grant_of_the_project(
    db: AsyncSession, world: World, google: FakeGoogle, kept: bool
) -> None:
    if kept:
        await connect(world.admin, google, subject="google-subject-2")
    google.id_token_claims = {"sub": DROPPED}
    assert (await connect(world.editor, google))["google_error"] == "google.unreachable"
    [issued] = [
        token for token, subject in google.subjects.items() if subject != "google-subject-2"
    ]
    google.refresh_id_token, google.userinfo_status = False, 403
    assert await retry_due(db) == 1
    pending = await db.scalar(select(GoogleRevocation))
    assert pending is not None
    assert pending.subject is None
    if kept:
        # It may be the account of a grant someone keeps: revoking could end theirs.
        assert google.revoked == []
        assert pending.revoked_at is None
        assert (await account_of(world.admin))["connected"] is True
    else:
        assert google.revoked == [issued]
        assert pending.revoked_at is not None


async def test_a_connection_under_way_when_an_account_never_known_is_revoked_keeps_nothing(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    google.id_token_claims = {"sub": DROPPED}
    assert (await connect(world.editor, google))["google_error"] == "google.unreachable"
    google.id_token_claims = {}
    google.refresh_id_token, google.userinfo_status = False, 403
    code, state = google.consent(await begin(world.admin.client), subject="google-subject-2")
    arrived, release = google.hold("code")
    finishing = asyncio.create_task(callback(world.admin.client, code, state))
    try:
        await asyncio.wait_for(arrived.wait(), 5)
        # Nobody keeps a grant of the project yet: the grant of the unknown account is
        # revoked, which may have ended the one being issued.
        assert await retry_due(db) == 1
    finally:
        release.set()
    assert (await finishing)[1] == {"google_error": "google.refused"}
    assert (await account_of(world.admin))["connected"] is False
    assert google.refresh_tokens == {}


async def test_a_grant_beyond_what_was_asked_for_is_not_kept(
    world: World, google: FakeGoogle
) -> None:
    drive = "https://www.googleapis.com/auth/drive"
    assert await connect(world.editor, google, extra=(drive,)) == {
        "google_error": "google.scope_unexpected"
    }
    assert (await account_of(world.editor))["connected"] is False
    assert google.refresh_tokens == {}


async def test_connecting_again_replaces_the_account(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    await connect(world.editor, google, email="Nora@Work.example")
    stored = (await accounts.get_account(db, world.editor.id)).refresh_token
    assert (await account_of(world.editor))["email"] == "nora@work.example"
    rows = await db.scalars(select(GoogleAccount).where(GoogleAccount.user_id == world.editor.id))
    assert len(rows.all()) == 1
    # The same Google account keeps its grant: revoking the old token would end the new one.
    assert google.revoked == []
    await connect(world.editor, google, subject="google-subject-2")
    assert google.revoked == [crypto.decrypt(stored)]


def test_the_access_log_never_shows_what_google_sends_back() -> None:
    code, state = "4/0AVG7fiQ-secret-code", "state-secret"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1:5000",
            "GET",
            f"/api/v1/google/callback?state={state}&code={code}&scope=openid",
            "1.1",
            302,
        ),
        None,
    )
    logger = logging.getLogger("uvicorn.access")
    assert all(handler.filter(record) for handler in logger.filters)
    rendered = record.getMessage()
    assert code not in rendered
    assert state not in rendered
    assert '"GET /api/v1/google/callback?<redacted> HTTP/1.1" 302' in rendered


async def test_the_account_is_for_a_browser_session(api: Api, world: World) -> None:
    client, _ = await api.token(world.editor)
    assert (await client.get("/google/account")).status_code == 403
    assert (await client.post("/google/connect", json={})).status_code == 403


# --- Disconnecting ------------------------------------------------------------------


async def test_disconnecting_revokes_at_google_and_forgets(
    api: Api, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    response = await world.editor.client.delete("/google/account")
    assert response.status_code == 200
    assert response.json() == {"revocation": "revoked"}
    assert google.revoked == [refresh]
    assert (await account_of(world.editor))["connected"] is False
    [event] = await api.audit(world.owner, action="google_account.disconnect")
    assert event["metadata"] == {"revocation": "revoked"}
    # Nothing to disconnect is fine.
    assert (await world.editor.client.delete("/google/account")).json() == {"revocation": "none"}


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError,
        httpx.ReadTimeout,
        Response(503),
        Response(400, json={"error": "invalid_request"}),
    ],
    ids=["down", "timeout", "unavailable", "bad-request"],
)
async def test_a_revocation_google_does_not_confirm_is_tried_again(
    api: Api, db: AsyncSession, world: World, google: FakeGoogle, answer: Any
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    google.revoke_answer = answer
    response = await world.editor.client.delete("/google/account")
    assert response.json() == {"revocation": "pending"}
    # Disconnecting again says the same while Google has yet to confirm.
    again = await world.editor.client.delete("/google/account")
    assert again.json() == {"revocation": "pending"}
    # Syna stops using it at once.
    assert (await account_of(world.editor))["connected"] is False
    assert (await start(world.editor, channel)).json()["code"] == "call.google_required"
    [event] = await api.audit(world.owner, action="google_account.disconnect")
    assert event["metadata"] == {"revocation": "pending"}
    # The grant waits, encrypted, for Google to answer.
    [pending] = (await db.scalars(select(GoogleRevocation))).all()
    assert pending.refresh_token is not None
    assert pending.refresh_token != refresh
    assert crypto.decrypt(pending.refresh_token) == refresh
    assert refresh in google.refresh_tokens
    # Still down: kept for later, and not tried again before then.
    assert await retry_due(db) == 1
    assert refresh in google.refresh_tokens
    assert await accounts.retry_revocations(db) == 0
    google.revoke_answer = None
    assert await retry_due(db) == 1
    assert google.refresh_tokens == {}
    db.expire_all()
    [done] = (await db.scalars(select(GoogleRevocation))).all()
    assert (done.refresh_token, done.revoked_at is not None, done.attempts) == (None, True, 3)
    [retried] = await api.audit(world.owner, action="google_account.revoke")
    assert retried["metadata"] == {"revocation": "revoked", "attempts": 3}
    # Nothing is left to try.
    assert await retry_due(db) == 0
    again = await world.editor.client.delete("/google/account")
    assert again.json() == {"revocation": "none"}


async def test_disconnecting_says_when_the_access_cannot_be_revoked(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    await db.execute(update(GoogleAccount).values(refresh_token="not-a-ciphertext"))
    await db.commit()
    response = await world.editor.client.delete("/google/account")
    assert response.json() == {"revocation": "abandoned"}
    assert google.revoked == []


async def test_retries_wait_longer_after_each_failure(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    waits = []
    for _ in range(9):
        await retry_due(db)
        row = await db.scalar(select(GoogleRevocation).execution_options(populate_existing=True))
        assert row is not None
        waits.append(round((row.next_attempt_at - row.created_at) / accounts.RETRY_EVERY))
        await db.rollback()
    # In quarters of an hour: doubling from the second attempt, then once a day.
    assert waits == [2, 4, 8, 16, 32, 64, 96, 96, 96]


async def test_a_revocation_never_confirmed_is_kept_and_reported(
    api: Api, db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    await db.execute(
        update(GoogleRevocation).values(
            created_at=func.now() - accounts.REVOCATION_OVERDUE_AFTER - timedelta(minutes=1)
        )
    )
    await db.commit()
    await retry_due(db)
    await retry_due(db)
    # Still kept with its token, and the audit log says so once.
    pending = await db.scalar(select(GoogleRevocation))
    assert pending is not None
    assert crypto.decrypt(pending.refresh_token) == refresh
    [event] = await api.audit(world.owner, action="google_account.revoke")
    assert (event["outcome"], event["metadata"]["revocation"]) == ("failure", "overdue")
    await db.rollback()
    # Google comes back: the grant ends after all.
    google.revoke_answer = None
    assert await retry_due(db) == 1
    assert google.refresh_tokens == {}


async def test_a_revocation_whose_token_cannot_be_read_is_given_up(
    api: Api, db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    await db.execute(update(GoogleRevocation).values(refresh_token="not-a-ciphertext"))
    await db.commit()
    assert await retry_due(db) == 1
    assert await db.scalar(select(GoogleRevocation)) is None
    [event] = await api.audit(world.owner, action="google_account.revoke")
    assert (event["outcome"], event["metadata"]["revocation"]) == ("failure", "abandoned")


@pytest.mark.parametrize("down", [False, True], ids=["google-up", "google-down"])
async def test_deactivating_the_account_ends_the_connection(
    api: Api, db: AsyncSession, world: World, google: FakeGoogle, down: bool
) -> None:
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    if down:
        google.revoke_answer = httpx.ConnectError
    response = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )
    assert response.status_code == 200, response.text
    assert await db.scalar(select(GoogleAccount)) is None
    [event] = await api.audit(world.owner, action="google_account.disconnect")
    assert event["target_id"] == str(world.editor.id)
    assert event["metadata"] == {
        "revocation": "pending" if down else "revoked",
        "reason": "deactivated",
    }
    if down:
        assert await db.scalar(select(GoogleRevocation.refresh_token)) is not None
    else:
        assert google.revoked == [refresh]


# --- One Google account, one grant ----------------------------------------------------------


async def test_a_google_account_two_people_connected_stays_with_the_other(
    api: Api, world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    await connect(world.admin, google)
    # Revoking would end the admin's grant too: Google ends every token of the account.
    response = await world.editor.client.delete("/google/account")
    assert response.json() == {"revocation": "shared"}
    assert google.revoked == []
    [event] = await api.audit(world.owner, action="google_account.disconnect")
    assert event["metadata"] == {"revocation": "shared"}
    assert (await start(world.admin, channel)).status_code == 201
    # The last one to let it go revokes it.
    response = await world.admin.client.delete("/google/account")
    assert response.json() == {"revocation": "revoked"}
    assert google.refresh_tokens == {}


async def test_reconnecting_with_fewer_permissions_keeps_the_grant(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    assert await connect(world.editor, google, drop=(meet.SCOPE,)) == {
        "google_error": "google.scope_denied"
    }
    # Revoking the narrower token would have ended the grant the person has.
    assert google.revoked == []
    assert refresh in google.refresh_tokens
    assert (await account_of(world.editor))["connected"] is True
    assert (await start(world.editor, channel)).status_code == 201


async def test_connecting_again_cancels_a_revocation_still_pending(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    google.revoke_answer = None
    await connect(world.editor, google)
    assert await db.scalar(select(GoogleRevocation)) is None
    assert await retry_due(db) == 0
    assert google.revoked == []
    assert (await start(world.editor, channel)).status_code == 201


async def test_a_grant_of_another_cloud_project_is_revoked_apart(
    db: AsyncSession, world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await meet_calls(world)
    use_client(monkeypatch, google, "111-old.apps.googleusercontent.com")
    await connect(world.editor, google)
    [old] = google.refresh_tokens
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    google.revoke_answer = None
    # The owner moves Syna to a client of another project; the person consents there.
    use_client(monkeypatch, google, "222-new.apps.googleusercontent.com")
    await connect(world.editor, google)
    [new] = [token for token in google.refresh_tokens if token != old]
    # Consenting in the new project leaves the grant of the old one to be revoked.
    [pending] = (await db.scalars(select(GoogleRevocation))).all()
    assert (pending.project, pending.subject) == ("111", "google-subject-1")
    assert await retry_due(db) == 1
    assert old not in google.refresh_tokens
    assert new in google.refresh_tokens
    assert (await start(world.editor, channel)).status_code == 201


async def test_a_grant_of_the_previous_cloud_project_is_not_used(
    db: AsyncSession, world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await meet_calls(world)
    use_client(monkeypatch, google, "111-old.apps.googleusercontent.com")
    await connect(world.editor, google)
    use_client(monkeypatch, google, "222-new.apps.googleusercontent.com")
    # Connecting again asks the new client for a grant of its own.
    assert (await start(world.editor, channel)).json()["code"] == "call.google_required"
    # Another person keeping the same Google account in the new project shares nothing with
    # the old grant: disconnecting it is revoked.
    await connect(world.admin, google)
    response = await world.editor.client.delete("/google/account")
    assert response.status_code == 200
    [event] = (await db.scalars(select(GoogleRevocation))).all()
    assert event.project == "111"
    assert event.revoked_at is not None
    assert (await start(world.admin, channel)).status_code == 201


async def test_a_grant_of_another_client_of_the_same_project_is_not_used(
    db: AsyncSession, world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await meet_calls(world)
    use_client(monkeypatch, google, "111-first.apps.googleusercontent.com")
    await connect(world.editor, google)
    assert (await account_of(world.editor))["meet"] is True
    use_client(monkeypatch, google, "111-second.apps.googleusercontent.com")
    # Google refreshes a grant only for the client that issued it.
    assert (await account_of(world.editor))["meet"] is False
    google.requests.clear()
    assert (await start(world.editor, channel)).json()["code"] == "call.google_required"
    account = await accounts.get_account(db, world.editor.id)
    assert account is not None
    with pytest.raises(accounts.GoogleError):
        accounts.connector_credentials(account)
    with pytest.raises(accounts.GoogleError):
        await accounts.access_token(account)
    assert google.requests == []


async def test_a_grant_of_another_client_naming_no_account_is_kept_until_it_is_known(
    db: AsyncSession, world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_client(monkeypatch, google, "111-first.apps.googleusercontent.com")
    google.id_token_claims = {"sub": DROPPED}
    assert (await connect(world.editor, google))["google_error"] == "google.unreachable"
    google.id_token_claims = {}
    [issued] = google.refresh_tokens
    use_client(monkeypatch, google, "111-second.apps.googleusercontent.com")
    # Someone keeps a grant in the project, which revoking a grant of an unknown account
    # could end.
    await connect(world.admin, google, subject="google-subject-2")
    google.requests.clear()
    assert await retry_due(db) == 1
    # The new client cannot ask Google whose grant it is: a refusal would say nothing.
    assert google.requests == []
    [pending] = (await db.scalars(select(GoogleRevocation))).all()
    assert (pending.subject, pending.revoked_at) == (None, None)
    assert crypto.decrypt(pending.refresh_token) == issued
    await db.rollback()
    # Back to the client that issued it, the grant is found out and revoked.
    use_client(monkeypatch, google, "111-first.apps.googleusercontent.com")
    assert await retry_due(db) == 1
    assert issued not in google.refresh_tokens


@pytest.mark.parametrize("issued", ["before", "after"])
async def test_a_connection_under_way_when_its_google_account_is_revoked_keeps_nothing(
    db: AsyncSession, world: World, google: FakeGoogle, issued: str
) -> None:
    await connect(world.editor, google)
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    google.revoke_answer = None
    code, state = google.consent(await begin(world.editor.client))
    arrived, release = google.hold("code")
    finishing = asyncio.create_task(callback(world.editor.client, code, state))
    try:
        await asyncio.wait_for(arrived.wait(), 5)
        new = list(google.refresh_tokens)[-1]
        scopes = google.refresh_tokens[new]
        # The earlier grant is revoked now, and with it the token being issued...
        assert await retry_due(db) == 1
        if issued == "after":
            # ...unless Google processed the revocation before issuing it.
            google.refresh_tokens[new] = scopes
    finally:
        release.set()
    assert (await finishing)[1] == {"google_error": "google.refused"}
    assert (await account_of(world.editor))["connected"] is False
    # Whatever Google did first, the new token is given back.
    assert google.revoked[-1] == new
    assert google.refresh_tokens == {}


# --- One change at a time ---------------------------------------------------------------


async def test_a_retry_waits_for_the_google_account_before_its_revocation(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    google.revoke_answer = Response(503)
    await world.editor.client.delete("/google/account")
    google.revoke_answer = None
    [owner] = (await db.execute(select(GoogleRevocation.project, GoogleRevocation.subject))).all()
    await make_due(db)
    async with SessionLocal() as connecting, SessionLocal() as worker:
        # A connection of the same Google account holds it, about to cancel the revocation.
        await accounts._lock_subject(connecting, *owner)
        retrying = asyncio.create_task(accounts.retry_revocations(worker))
        try:
            await wait_until_blocked(retrying)
            assert not retrying.done()
            # The worker waits without holding the row the connection deletes.
            async with SessionLocal() as other:
                await other.execute(select(GoogleRevocation.id).with_for_update(nowait=True))
                await other.rollback()
        finally:
            await connecting.rollback()
        assert await retrying == 1
    assert google.refresh_tokens == {}


async def test_two_people_swapping_google_accounts_at_once_both_connect(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google, subject="google-subject-1")
    await connect(world.admin, google, subject="google-subject-2")
    swaps = [
        google.consent(await begin(world.editor.client), subject="google-subject-2"),
        google.consent(await begin(world.admin.client), subject="google-subject-1"),
    ]
    arrived, release = google.hold("code")
    finishing = [
        asyncio.create_task(callback(actor.client, *attempt))
        for actor, attempt in zip((world.editor, world.admin), swaps, strict=True)
    ]
    await asyncio.wait_for(arrived.wait(), 5)
    release.set()
    # Each locks both Google accounts in the same order: neither deadlocks the other. The
    # first to finish revokes the grant it replaces, which ends the token the other was
    # being issued for that Google account, unless Google issues it after that.
    outcomes = [(await task)[1] for task in finishing]
    assert {"google": "connected"} in outcomes
    assert all(
        outcome in ({"google": "connected"}, {"google_error": "google.refused"})
        for outcome in outcomes
    )


async def test_a_disconnect_waits_for_a_call_using_the_grant(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    [refresh] = google.refresh_tokens
    arrived, release = google.hold("spaces")
    call = asyncio.create_task(start(world.editor, channel))
    await asyncio.wait_for(arrived.wait(), 5)
    disconnect = asyncio.create_task(world.editor.client.delete("/google/account"))
    try:
        await wait_until_blocked(disconnect)
        # The grant is still there while the call creates its meeting with it.
        assert not disconnect.done()
        assert google.revoked == []
    finally:
        release.set()
    assert (await call).status_code == 201
    assert (await disconnect).json() == {"revocation": "revoked"}
    assert google.revoked == [refresh]


async def test_a_connection_finishing_after_deactivation_keeps_nothing(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client))
    arrived, release = google.hold("code")
    finishing = asyncio.create_task(callback(world.editor.client, code, state))
    await asyncio.wait_for(arrived.wait(), 5)
    try:
        response = await world.owner.client.patch(
            f"/instance/users/{world.editor.id}", json={"is_active": False}
        )
        assert response.status_code == 200, response.text
    finally:
        release.set()
    _, query = await finishing
    assert query == {"google_error": "google.invalid_state"}
    assert await db.scalar(select(GoogleAccount)) is None
    # What Google issued meanwhile is given back.
    assert google.refresh_tokens == {}


async def test_a_session_expiring_while_google_answers_keeps_nothing(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client))
    arrived, release = google.hold("code")
    finishing = asyncio.create_task(callback(world.editor.client, code, state))
    try:
        await asyncio.wait_for(arrived.wait(), 5)
        # The session ends by the clock after the callback started.
        await db.execute(
            update(UserSession)
            .where(UserSession.user_id == world.editor.id)
            .values(expires_at=func.clock_timestamp())
        )
        await db.commit()
    finally:
        release.set()
    _, query = await finishing
    assert query == {"google_error": "google.invalid_state"}
    assert await db.scalar(select(GoogleAccount)) is None
    assert google.refresh_tokens == {}


async def test_a_session_expiring_while_its_google_account_is_waited_for_keeps_nothing(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    code, state = google.consent(await begin(world.editor.client))
    # The session ends by the clock in a moment.
    lifetime = 2
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.editor.id)
        .values(expires_at=func.clock_timestamp() + timedelta(seconds=lifetime))
    )
    await db.commit()
    started = time.monotonic()
    async with SessionLocal() as other:
        # Something else holds the Google account the connection names.
        await accounts._lock_subject(other, oauth.project(), "google-subject-1")
        finishing = asyncio.create_task(callback(world.editor.client, code, state))
        try:
            await wait_until_blocked(finishing)
            assert not finishing.done()
            await asyncio.sleep(lifetime + 0.2 - (time.monotonic() - started))
        finally:
            await other.rollback()
    _, query = await finishing
    assert query == {"google_error": "google.invalid_state"}
    assert await db.scalar(select(GoogleAccount)) is None
    # What Google issued is given back.
    assert google.refresh_tokens == {}


async def test_two_connections_at_once_leave_one_grant(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    first = google.consent(await begin(world.editor.client), subject="google-subject-1")
    second = google.consent(await begin(world.editor.client), subject="google-subject-2")
    arrived, release = google.hold("code")
    finishing = [
        asyncio.create_task(callback(world.editor.client, *attempt)) for attempt in (first, second)
    ]
    await asyncio.wait_for(arrived.wait(), 5)
    release.set()
    for task in finishing:
        assert (await task)[1] == {"google": "connected"}
    [stored] = (await db.scalars(select(GoogleAccount))).all()
    # The grant replaced is revoked, never left behind at Google.
    assert list(google.refresh_tokens) == [crypto.decrypt(stored.refresh_token)]


# --- For the Google connectors --------------------------------------------------------


async def test_the_grant_fits_the_oauth_sign_in_of_the_google_connectors(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await connect(world.editor, google)
    account = await accounts.get_account(db, world.editor.id)
    assert account is not None
    config, secrets_ = accounts.connector_credentials(account)
    parsed = GoogleAuthConfig.model_validate(config)
    secret = GoogleAuthSecrets.model_validate(secrets_)
    assert (parsed.auth, parsed.client_id) == ("oauth", CLIENT_ID)
    assert secret.refresh_token is not None
    assert secret.refresh_token.get_secret_value() in google.refresh_tokens


# --- Google Meet calls ----------------------------------------------------------------


async def meet_calls(world: World) -> dict:
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"calls": "google_meet"}
    )
    assert response.status_code == 200, response.text
    return await create_channel(world.editor, world.general, "launch-plan")


async def start(actor: Actor, channel: dict) -> Response:
    return await actor.client.post(f"/conversations/{channel['id']}/calls", json={})


async def test_a_call_creates_a_google_meet_meeting(
    api: Api, world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    workspace = (await world.editor.client.get(f"/workspaces/{world.acme}")).json()
    assert workspace["calls"] == "google_meet"
    await connect(world.editor, google)
    response = await start(world.editor, channel)
    assert response.status_code == 201, response.text
    message = response.json()
    assert message["call"] == {"url": MEET_LINK, "host": "meet.google.com"}
    assert message["body"] == "started a call"
    # Nothing about the conversation goes to Google.
    [space] = google.spaces
    assert space["body"] == "{}"
    [event] = await api.audit(world.owner, world.acme, action="conversation.start_call")
    assert event["metadata"] == {"host": "meet.google.com"}


async def test_without_google_a_call_uses_the_own_link_or_asks(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    refused = await start(world.editor, channel)
    assert refused.status_code == 409
    assert refused.json()["code"] == "call.google_required"
    await world.editor.client.put("/auth/me/meeting-link", json={"url": "https://zoom.us/j/9"})
    response = await start(world.editor, channel)
    assert response.status_code == 201, response.text
    assert response.json()["call"]["url"] == "https://zoom.us/j/9"
    assert google.spaces == []


async def test_a_revoked_grant_asks_to_connect_again(world: World, google: FakeGoogle) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    google.refresh_tokens.clear()
    response = await start(world.editor, channel)
    assert response.status_code == 409
    assert response.json()["code"] == "call.google_reconnect"


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("ACCESS_TOKEN_SCOPE_INSUFFICIENT", "call.google_reconnect"),
        ("SERVICE_DISABLED", "call.google_not_allowed"),
        ("IAM_PERMISSION_DENIED", "call.google_not_allowed"),
        (None, "call.google_not_allowed"),
    ],
)
async def test_only_a_refusal_consent_can_fix_asks_to_connect_again(
    world: World, google: FakeGoogle, reason: str | None, code: str
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    google.meet_status, google.meet_reason = 403, reason
    response = await start(world.editor, channel)
    assert response.status_code == 409
    assert response.json()["code"] == code


async def test_a_google_failure_posts_no_call(world: World, google: FakeGoogle) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    google.meet_status = 503
    response = await start(world.editor, channel)
    assert response.status_code == 502
    assert response.json()["code"] == "call.google_failed"
    history = await world.editor.client.get(f"/conversations/{channel['id']}/messages")
    assert all(item.get("call") is None for item in history.json()["items"])


async def test_a_rate_limited_call_creates_no_meeting(world: World, google: FakeGoogle) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    for _ in range(calls.by_person.limit):
        assert (await start(world.editor, channel)).status_code == 201
    created = len(google.spaces)
    refused = await start(world.editor, channel)
    assert refused.status_code == 429
    assert len(google.spaces) == created


@pytest.mark.parametrize("refusal", ["archived", "thread", "messages", "direct"])
async def test_a_refused_post_creates_no_meeting(
    api: Api, world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    thread_root_id = None
    if refusal == "archived":
        archived = await world.editor.client.post(f"/conversations/{channel['id']}/archive")
        assert archived.status_code == 200, archived.text
    elif refusal == "thread":
        thread_root_id = "00000000-0000-4000-8000-000000000000"
    elif refusal == "messages":
        limiter = RateLimiter(limit=1, window=60.0)
        limiter.hit(str(world.editor.id))
        monkeypatch.setattr(throttle, "posts", limiter)
    else:
        # A direct conversation with a guest who has left the workspace.
        guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example", channel)
        channel = await open_direct(world.editor, world.acme, guest)
        removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{guest.id}")
        assert removed.status_code == 204, removed.text
    google.requests.clear()
    response = await world.editor.client.post(
        f"/conversations/{channel['id']}/calls", json={"thread_root_id": thread_root_id}
    )
    assert response.status_code in (404, 409, 429), response.text
    # Google is not even asked for an access token.
    assert google.requests == []


async def test_without_a_client_the_profile_offers_no_meetings(
    world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    await connect(world.editor, google)
    assert (await account_of(world.editor))["meet"] is True
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    account = await account_of(world.editor)
    assert (account["connected"], account["meet"]) == (True, False)
    # It can still be disconnected.
    response = await world.editor.client.delete("/google/account")
    assert response.json() == {"revocation": "revoked"}


async def test_a_thread_deleted_while_google_creates_the_meeting_waits_for_the_call(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    # A thread whose first message is deleted lives on through its last reply.
    root = await post(world.editor, channel, "plan")
    reply = await post(world.editor, channel, "ok", thread_root_id=root["id"])
    deleted = await world.editor.client.delete(f"/messages/{root['id']}")
    assert deleted.status_code == 204, deleted.text
    arrived, release = google.hold("spaces")
    call = asyncio.create_task(
        world.editor.client.post(
            f"/conversations/{channel['id']}/calls", json={"thread_root_id": root["id"]}
        )
    )
    await asyncio.wait_for(arrived.wait(), 5)
    removing = asyncio.create_task(world.editor.client.delete(f"/messages/{reply['id']}"))
    try:
        await wait_until_blocked(removing)
        # Deleting the last reply waits for the call that goes in its thread.
        assert not removing.done()
    finally:
        release.set()
    response = await call
    assert response.status_code == 201, response.text
    assert response.json()["thread_root_id"] == root["id"]
    assert (await removing).status_code == 204
    assert len(google.spaces) == 1


async def test_a_removal_from_the_channel_before_the_call_locks_it_creates_no_meeting(
    world: World, google: FakeGoogle
) -> None:
    await meet_calls(world)
    private = await create_channel(world.editor, world.general, "reorg", is_private=True)
    await connect(world.editor, google)
    google.requests.clear()
    async with SessionLocal() as removing:
        # A removal holds the conversation and has taken the person out, not yet committed.
        await removing.execute(
            select(Conversation.id)
            .where(Conversation.id == private["id"])
            .with_for_update(key_share=True)
        )
        await removing.execute(
            delete(ConversationMember).where(
                ConversationMember.conversation_id == private["id"],
                ConversationMember.user_id == world.editor.id,
            )
        )
        call = asyncio.create_task(start(world.editor, private))
        await wait_until_blocked(call)
        assert not call.done()
        await removing.commit()
    response = await call
    assert response.status_code == 404, response.text
    # Google is not even asked for an access token.
    assert google.requests == []


async def test_a_call_joining_a_channel_locks_it_as_a_first_post_does(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.admin, google)
    google.requests.clear()
    async with SessionLocal() as posting:
        # A first post of the same person has joined the channel, not yet committed, and is
        # about to lock the conversation.
        posting.add(
            ConversationMember(
                workspace_id=world.acme,
                conversation_id=channel["id"],
                user_id=world.admin.id,
                notify=NotifyLevel.ALL,
            )
        )
        await posting.flush()
        call = asyncio.create_task(start(world.admin, channel))
        try:
            await wait_until_blocked(call)
            assert not call.done()
            # The call waits for the membership without holding the conversation, and before
            # asking Google for anything: the post goes on.
            await posting.execute(
                select(Conversation.id)
                .where(Conversation.id == channel["id"])
                .with_for_update(key_share=True, nowait=True)
            )
            assert google.requests == []
        finally:
            await posting.rollback()
    response = await call
    assert response.status_code == 201, response.text
    assert len(google.spaces) == 1
    members = await world.admin.client.get(f"/conversations/{channel['id']}/members")
    assert str(world.admin.id) in {member["user_id"] for member in members.json()}


async def test_a_thread_deleted_before_the_call_locks_it_creates_no_meeting(
    world: World, google: FakeGoogle
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    root = await post(world.editor, channel, "plan")
    google.requests.clear()
    async with SessionLocal() as deleting:
        # Deleting the first message of a thread without replies ends the thread; it holds
        # the message, not yet committed.
        await deleting.execute(
            update(Message).where(Message.id == root["id"]).values(deleted_at=func.now())
        )
        call = asyncio.create_task(
            world.editor.client.post(
                f"/conversations/{channel['id']}/calls", json={"thread_root_id": root["id"]}
            )
        )
        await wait_until_blocked(call)
        assert not call.done()
        await deleting.commit()
    response = await call
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "message.thread_not_found"
    # Google is not even asked for an access token.
    assert google.requests == []


async def test_meet_calls_stop_when_the_instance_loses_its_client(
    world: World, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    await world.admin.client.put("/auth/me/meeting-link", json={"url": "https://zoom.us/j/9"})
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    # The conversation screens no longer offer calls.
    workspace = (await world.editor.client.get(f"/workspaces/{world.acme}")).json()
    assert workspace["calls"] == "off"
    # Whoever tries all the same is told calls are off, with a Google account or a saved link.
    for actor in (world.editor, world.admin):
        response = await start(actor, channel)
        assert response.status_code == 409
        assert response.json()["code"] == "call.off"
    assert google.spaces == []
    # Other settings of the workspace can still be changed.
    other = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"call_link_hosts": ["zoom.us"]}
    )
    assert other.status_code == 200, other.text


async def test_only_a_google_meet_link_is_posted(world: World, google: FakeGoogle) -> None:
    channel = await meet_calls(world)
    await connect(world.editor, google)
    google.meeting_uri = "https://evil.example/join"
    response = await start(world.editor, channel)
    assert response.status_code == 502
    assert response.json()["code"] == "call.google_failed"


# --- Rolling back -------------------------------------------------------------------------

MIGRATION = "2bb2130ce8c2"


async def test_rolling_back_turns_google_meet_calls_off(
    db: AsyncSession, world: World, google: FakeGoogle
) -> None:
    await meet_calls(world)
    response = await world.owner.client.patch(
        f"/workspaces/{world.other}/settings", json={"calls": "personal"}
    )
    assert response.status_code == 200, response.text
    calls_of = text("SELECT id::text, settings->>'calls' FROM workspaces WHERE kind = 'company'")
    try:
        await run_migration(MIGRATION, downgrade=True)
        modes = dict((await db.execute(calls_of)).tuples().all())
        # The version before knows these settings again; other workspaces keep theirs.
        assert modes[world.acme] == "off"
        assert modes[world.other] == "personal"
        assert await db.scalar(text("SELECT to_regclass('google_accounts')")) is None
    finally:
        await db.rollback()
        await run_migration(MIGRATION)
