"""Single sign-on with OpenID Connect, against an identity provider faked inside the tests."""

import base64
import hashlib
import json
import secrets
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto
from syna.auth import oidc
from syna.auth.models import IdentityLink, IdentityProvider, SessionMethod, User, UserSession

from .conftest import PASSWORD, Actor, Api, World

ISSUER = "https://idp.example.com"
CLIENT_ID = "syna-client"
CLIENT_SECRET = "client-secret-value"
REDIRECT_URI = "http://localhost:5180/api/v1/auth/oidc/callback"


class FakeIdentityProvider:
    """Discovery, JWKS, token and userinfo endpoints, served through an httpx mock transport."""

    def __init__(self) -> None:
        self.kid = "key-1"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.grants: dict[str, dict[str, Any]] = {}
        self.userinfo: dict[str, dict[str, Any]] = {}
        self.jwks_fetches = 0

    def rotate_key(self) -> None:
        self.kid = f"key-{int(self.kid.split('-')[1]) + 1}"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def sign(self, claims: dict[str, Any], **headers: Any) -> str:
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid, **headers})

    def authorize(
        self,
        location: str,
        *,
        id_token: Callable[[dict[str, Any]], str] | None = None,
        userinfo: dict[str, Any] | None = None,
        **claims: Any,
    ) -> tuple[str, str]:
        """The person signs in at the provider: returns the code and state sent back."""
        assert location.startswith(f"{ISSUER}/authorize?")
        query = {key: values[0] for key, values in parse_qs(urlparse(location).query).items()}
        assert query["client_id"] == CLIENT_ID
        assert query["redirect_uri"] == REDIRECT_URI
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        assert set(query["scope"].split()) >= {"openid", "email"}
        now = int(time.time())
        token_claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "subject-1",
            "email": "nora@example.com",
            "email_verified": True,
            "name": "Nora North",
            "nonce": query["nonce"],
            "iat": now,
            "exp": now + 300,
            **claims,
        }
        code = secrets.token_urlsafe(16)
        self.grants[code] = {
            "claims": {key: value for key, value in token_claims.items() if value is not None},
            "challenge": query["code_challenge"],
            "id_token": id_token,
        }
        if userinfo is not None:
            self.userinfo[f"access-{code}"] = userinfo
        return code, query["state"]

    def document(self) -> dict[str, Any]:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks",
            "userinfo_endpoint": f"{ISSUER}/userinfo",
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def _token(self, request: httpx.Request) -> Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        credentials = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        if request.headers.get("authorization") != f"Basic {credentials}":
            return Response(401, json={"error": "invalid_client"})
        grant = self.grants.pop(form.get("code", ""), None)
        if grant is None or form.get("redirect_uri") != REDIRECT_URI:
            return Response(400, json={"error": "invalid_grant"})
        verifier = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        if base64.urlsafe_b64encode(verifier).decode().rstrip("=") != grant["challenge"]:
            return Response(400, json={"error": "invalid_grant"})
        make = grant["id_token"] or self.sign
        return Response(
            200,
            json={
                "access_token": f"access-{form['code']}",
                "token_type": "Bearer",
                "id_token": make(grant["claims"]),
            },
        )

    def handler(self, request: httpx.Request) -> Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return Response(200, json=self.document())
        if path == "/jwks":
            self.jwks_fetches += 1
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return Response(200, json={"keys": [{**jwk, "kid": self.kid, "use": "sig"}]})
        if path == "/token":
            return self._token(request)
        if path == "/userinfo":
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            return Response(200, json=self.userinfo.get(token, {}))
        return Response(404)


@pytest.fixture
def idp(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeIdentityProvider]:
    fake = FakeIdentityProvider()
    oidc.clear_caches()
    monkeypatch.setattr(oidc, "transport", httpx.MockTransport(fake.handler))
    yield fake
    oidc.clear_caches()


async def add_provider(admin: Actor, **fields: Any) -> dict:
    payload = {
        "name": "Acme SSO",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "allowed_domains": ["example.com"],
        **fields,
    }
    response = await admin.client.post("/instance/identity-providers", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def sign_in(
    client: AsyncClient,
    provider_id: str,
    idp: FakeIdentityProvider,
    *,
    next_path: str | None = None,
    **claims: Any,
) -> Response:
    """Start single sign-on, sign in at the provider, and come back to the callback."""
    params = {"next": next_path} if next_path else None
    start = await client.get(f"/auth/oidc/{provider_id}/start", params=params)
    assert start.status_code == 302, start.text
    code, state = idp.authorize(start.headers["location"], **claims)
    return await client.get("/auth/oidc/callback", params={"code": code, "state": state})


def sso_error(response: Response) -> str | None:
    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    assert (location.scheme, location.netloc) == ("http", "localhost:5180")
    return parse_qs(location.query).get("sso_error", [None])[0]


# --- Providers --------------------------------------------------------------


async def test_instance_admin_manages_providers_and_never_sees_the_secret(
    api: Api, db: AsyncSession, world: World
) -> None:
    created = await add_provider(world.owner, scopes=["openid", "email"])

    assert created == {
        "id": created["id"],
        "name": "Acme SSO",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "scopes": ["openid", "email"],
        "allowed_domains": ["example.com"],
        "enabled": True,
        "redirect_uri": REDIRECT_URI,
        "created_at": created["created_at"],
        "updated_at": created["updated_at"],
    }
    stored = await db.scalar(select(IdentityProvider.client_secret))
    assert CLIENT_SECRET not in stored
    assert crypto.decrypt(stored) == CLIENT_SECRET

    url = f"/instance/identity-providers/{created['id']}"
    updated = await world.owner.client.patch(
        url, json={"client_secret": "rotated-secret", "allowed_domains": ["Example.org"]}
    )
    assert updated.status_code == 200
    assert updated.json()["allowed_domains"] == ["example.org"]
    listed = await world.owner.client.get("/instance/identity-providers")
    for body in (created, updated.json(), *listed.json()):
        assert "client_secret" not in body
        assert CLIENT_SECRET not in json.dumps(body)
        assert "rotated-secret" not in json.dumps(body)
    audit = await api.audit(world.owner)
    assert "rotated-secret" not in json.dumps(audit)
    assert CLIENT_SECRET not in json.dumps(audit)
    [change] = [event for event in audit if event["action"] == "identity_provider.update"]
    assert change["metadata"]["changes"] == {
        "client_secret": "replaced",
        "allowed_domains": {"from": ["example.com"], "to": ["example.org"]},
    }

    assert (await world.owner.client.delete(url)).status_code == 204
    missing = await world.owner.client.delete(url)
    assert (missing.status_code, missing.json()["code"]) == (404, "identity_provider.not_found")
    actions = {event["action"] for event in await api.audit(world.owner)}
    assert {"identity_provider.create", "identity_provider.delete"} <= actions


async def test_only_the_instance_admin_manages_providers(api: Api, world: World) -> None:
    created = await add_provider(world.owner)
    token_client, _ = await api.token(world.owner)

    for client in (world.admin.client, token_client):
        for response in (
            await client.get("/instance/identity-providers"),
            await client.post("/instance/identity-providers", json={}),
            await client.delete(f"/instance/identity-providers/{created['id']}"),
        ):
            assert response.status_code == 403


async def test_provider_settings_are_validated(world: World) -> None:
    base = {"name": "SSO", "issuer": ISSUER, "client_id": "c", "client_secret": "s"}
    url = "/instance/identity-providers"

    for invalid in (
        {"issuer": "http://idp.example.com"},
        {"issuer": "https://idp.example.com?tenant=1"},
        {"scopes": ["profile", "email"]},
        {"scopes": ["openid"]},
        {"allowed_domains": ["not a domain"]},
        {"client_secret": ""},
    ):
        response = await world.owner.client.post(url, json={**base, **invalid})
        assert (response.status_code, response.json()["code"]) == (422, "request.invalid")
    local = await world.owner.client.post(url, json={**base, "issuer": "http://localhost:8080"})
    assert local.status_code == 201


async def test_enabled_providers_are_offered_on_the_sign_in_page(
    anonymous: AsyncClient, world: World
) -> None:
    status = (await anonymous.get("/auth/status")).json()
    assert status == {"setup_required": False, "identity_providers": []}
    keys = [
        provider["key"] for provider in (await anonymous.get("/instance")).json()["auth_providers"]
    ]
    assert keys == ["local"]

    created = await add_provider(world.owner)
    await add_provider(world.owner, name="Disabled", enabled=False)

    status = (await anonymous.get("/auth/status")).json()
    assert status["identity_providers"] == [{"id": created["id"], "name": "Acme SSO"}]
    info = (await anonymous.get("/instance")).json()
    assert info["auth_providers"] == [
        {"key": "local", "label": "Email and password", "kind": "password"},
        {"key": "oidc", "label": "Single sign-on", "kind": "redirect"},
    ]
    assert "single_sign_on" in info["capabilities"]


# --- Signing in -------------------------------------------------------------


async def test_new_person_of_an_allowed_domain_gets_an_account(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()

    start = await client.get(f"/auth/oidc/{provider['id']}/start", params={"next": "/w/acme"})
    flow_cookie = start.headers["set-cookie"].lower()
    assert flow_cookie.startswith("syna_oidc=")
    assert "httponly" in flow_cookie
    assert "path=/api/v1/auth/oidc" in flow_cookie
    code, state = idp.authorize(start.headers["location"])
    done = await client.get("/auth/oidc/callback", params={"code": code, "state": state})

    assert done.status_code == 302
    assert done.headers["location"] == "http://localhost:5180/w/acme"
    assert "syna_session" in client.cookies
    me = (await client.get("/auth/me")).json()
    assert (me["user"]["email"], me["user"]["name"]) == ("nora@example.com", "Nora North")
    assert (me["user"]["has_password"], me["user"]["two_step_enabled"]) == (False, False)
    # A personal workspace, and nothing else: memberships come from invites.
    assert [workspace["kind"] for workspace in me["workspaces"]] == ["personal"]
    link = (await db.execute(select(IdentityLink.issuer, IdentityLink.subject))).one()
    assert tuple(link) == (ISSUER, "subject-1")
    events = {
        event["action"]: event
        for event in reversed(await api.audit(world.owner))
        if event["actor"] and event["actor"]["user_id"] == me["user"]["id"]
    }
    assert events["user.create"]["metadata"] == {"email": "nora@example.com", "provider": "oidc"}
    assert events["auth.sign_in"]["metadata"] == {
        "provider": "oidc",
        "identity_provider_id": provider["id"],
    }
    assert events["user.link_identity"]["metadata"]["issuer"] == ISSUER

    # Signing out ends the Syna session only.
    assert (await client.post("/auth/logout")).status_code == 204
    assert (await client.get("/auth/me")).status_code == 401
    # The link wins over the email: a changed address still reaches the same account.
    again = await sign_in(client, provider["id"], idp, email="nora.north@example.com")
    assert sso_error(again) is None
    assert (await client.get("/auth/me")).json()["user"]["id"] == me["user"]["id"]


async def test_a_sign_in_for_the_app_is_marked(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    challenge = "c" * 43
    asked = f"/app/authorize?challenge={challenge}&state=s"
    for next_path in (asked, "/w/acme"):
        done = await sign_in(api.client(), provider["id"], idp, next_path=next_path)
        assert sso_error(done) is None
    marks = select(UserSession.for_app).where(UserSession.method == SessionMethod.OIDC)
    assert set(await db.scalars(marks)) == {challenge, None}


async def test_landing_page_never_leaves_the_app(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)

    for next_path in ("//evil.example.com/x", "https://evil.example.com", "/\\evil.example.com"):
        done = await sign_in(api.client(), provider["id"], idp, next_path=next_path)
        assert done.headers["location"] == "http://localhost:5180/"


async def test_state_must_match_the_flow_of_this_browser(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()

    start = await client.get(f"/auth/oidc/{provider['id']}/start")
    code, state = idp.authorize(start.headers["location"])
    wrong = await client.get("/auth/oidc/callback", params={"code": code, "state": "forged"})
    assert sso_error(wrong) == "oidc.invalid_state"
    assert "syna_session" not in client.cookies

    # Another browser, without the flow cookie, cannot finish it either.
    start = await client.get(f"/auth/oidc/{provider['id']}/start")
    code, state = idp.authorize(start.headers["location"])
    elsewhere = await api.client().get("/auth/oidc/callback", params={"code": code, "state": state})
    assert sso_error(elsewhere) == "oidc.invalid_state"
    tampered = api.client(cookies={"syna_oidc": "not-encrypted"})
    forged = await tampered.get("/auth/oidc/callback", params={"code": code, "state": state})
    assert sso_error(forged) == "oidc.invalid_state"

    [event, *_] = await api.audit(world.owner, action="auth.sign_in")
    assert (event["outcome"], event["metadata"]["reason"]) == ("failure", "oidc.invalid_state")


async def test_expired_flow_is_refused(
    api: Api, idp: FakeIdentityProvider, monkeypatch: pytest.MonkeyPatch, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()
    start = await client.get(f"/auth/oidc/{provider['id']}/start")
    code, state = idp.authorize(start.headers["location"])

    later = time.time() + 601
    monkeypatch.setattr("syna.auth.sso.time.time", lambda: later)
    done = await client.get("/auth/oidc/callback", params={"code": code, "state": state})

    assert sso_error(done) == "oidc.invalid_state"


async def test_provider_error_is_reported(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()
    start = await client.get(f"/auth/oidc/{provider['id']}/start")
    _, state = idp.authorize(start.headers["location"])

    denied = await client.get(
        "/auth/oidc/callback", params={"error": "access_denied", "state": state}
    )

    assert sso_error(denied) == "oidc.provider_error"


def _tampered(fake: FakeIdentityProvider) -> Callable[[dict[str, Any]], str]:
    def make(claims: dict[str, Any]) -> str:
        header, payload, signature = fake.sign(claims).split(".")
        forged = {**claims, "email": "owner@example.com"}
        payload = base64.urlsafe_b64encode(json.dumps(forged).encode()).decode().rstrip("=")
        return f"{header}.{payload}.{signature}"

    return make


@pytest.mark.parametrize(
    "case",
    [
        "wrong_nonce",
        "tampered",
        "wrong_audience",
        "expired",
        "wrong_issuer",
        "unknown_key",
        "unsigned",
        "shared_secret",
    ],
)
async def test_invalid_id_tokens_are_refused(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World, case: str
) -> None:
    provider = await add_provider(world.owner)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims: dict[str, Any] = {}
    id_token = None
    if case == "wrong_nonce":
        claims = {"nonce": "another-sign-in"}
    elif case == "tampered":
        id_token = _tampered(idp)
    elif case == "wrong_audience":
        claims = {"aud": "another-client"}
    elif case == "expired":
        claims = {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200}
    elif case == "wrong_issuer":
        claims = {"iss": "https://evil.example.com"}
    elif case == "unknown_key":
        id_token = lambda c: jwt.encode(c, other_key, "RS256", headers={"kid": idp.kid})  # noqa: E731
    elif case == "unsigned":
        id_token = lambda c: jwt.encode(c, None, "none")  # noqa: E731
    elif case == "shared_secret":
        id_token = lambda c: jwt.encode(c, CLIENT_SECRET * 2, "HS256")  # noqa: E731
    client = api.client()

    done = await sign_in(client, provider["id"], idp, id_token=id_token, **claims)

    assert sso_error(done) == "oidc.invalid_id_token"
    assert "syna_session" not in client.cookies
    assert await db.scalar(select(User.id).where(User.email == "nora@example.com")) is None


async def test_email_must_be_verified(api: Api, idp: FakeIdentityProvider, world: World) -> None:
    provider = await add_provider(world.owner)

    for verified in (False, None, "false"):
        done = await sign_in(api.client(), provider["id"], idp, email_verified=verified)
        assert sso_error(done) == "oidc.email_not_verified"
    # Some providers send the flag as a string.
    done = await sign_in(api.client(), provider["id"], idp, email_verified="true")
    assert sso_error(done) is None


async def test_email_can_come_from_userinfo(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()

    missing = await sign_in(client, provider["id"], idp, email=None, email_verified=None)
    assert sso_error(missing) == "oidc.email_missing"
    done = await sign_in(
        client,
        provider["id"],
        idp,
        email=None,
        email_verified=None,
        userinfo={"sub": "subject-1", "email": "Nora@Example.com", "email_verified": True},
    )
    assert sso_error(done) is None
    assert (await client.get("/auth/me")).json()["user"]["email"] == "nora@example.com"


async def test_other_domains_need_an_invitation(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)

    refused = await sign_in(api.client(), provider["id"], idp, email="olga@elsewhere.org")
    assert sso_error(refused) == "oidc.invitation_required"
    assert await db.scalar(select(User.id).where(User.email == "olga@elsewhere.org")) is None

    # A pending invite for the email is honoured: the account is created and joins.
    await api.invite(world.owner, world.acme, "olga@elsewhere.org", role="viewer", clearance_rank=0)
    client = api.client()
    done = await sign_in(client, provider["id"], idp, email="olga@elsewhere.org")
    assert sso_error(done) is None
    me = (await client.get("/auth/me")).json()
    roles = {workspace["name"]: workspace["role"] for workspace in me["workspaces"]}
    assert roles == {"Acme": "viewer", "Nora North": "owner"}
    assert (await world.owner.client.get(f"/workspaces/{world.acme}/invites")).json() == []


async def test_existing_account_is_linked_only_by_a_provider_trusted_for_its_domain(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World
) -> None:
    """Otherwise any provider asserting an email would take over the account."""
    untrusted = await add_provider(world.owner, name="Other", allowed_domains=["elsewhere.org"])

    refused = await sign_in(api.client(), untrusted["id"], idp, email=world.editor.email)
    assert sso_error(refused) == "oidc.link_refused"
    assert await db.scalar(select(IdentityLink.id)) is None

    trusted = await add_provider(world.owner)
    client = api.client()
    linked = await sign_in(client, trusted["id"], idp, email=world.editor.email)
    assert sso_error(linked) is None
    me = (await client.get("/auth/me")).json()
    assert me["user"]["id"] == str(world.editor.id)
    assert me["user"]["has_password"] is True
    password = await api.client().post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert password.status_code == 200
    # Once linked, the identity signs in whatever the domains of the provider.
    other = api.client()
    again = await sign_in(other, untrusted["id"], idp, email=world.editor.email)
    assert sso_error(again) is None


async def test_deactivated_accounts_cannot_sign_in(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    first = await sign_in(api.client(), provider["id"], idp, email=world.editor.email)
    assert sso_error(first) is None
    await world.owner.client.patch(f"/instance/users/{world.editor.id}", json={"is_active": False})
    await world.owner.client.patch(f"/instance/users/{world.viewer.id}", json={"is_active": False})

    client = api.client()
    linked = await sign_in(client, provider["id"], idp, email=world.editor.email)
    assert sso_error(linked) == "auth.account_deactivated"
    by_email = await sign_in(client, provider["id"], idp, sub="subject-2", email=world.viewer.email)
    assert sso_error(by_email) == "auth.account_deactivated"
    assert "syna_session" not in client.cookies


async def test_rotated_signing_keys_are_fetched_again(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)

    assert sso_error(await sign_in(api.client(), provider["id"], idp)) is None
    assert sso_error(await sign_in(api.client(), provider["id"], idp)) is None
    assert idp.jwks_fetches == 1

    idp.rotate_key()
    assert sso_error(await sign_in(api.client(), provider["id"], idp)) is None
    assert idp.jwks_fetches == 2


async def test_disabled_provider_cannot_be_used(
    api: Api, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    url = f"/instance/identity-providers/{provider['id']}"
    client = api.client()
    start = await client.get(f"/auth/oidc/{provider['id']}/start")
    code, state = idp.authorize(start.headers["location"])

    await world.owner.client.patch(url, json={"enabled": False})

    late = await client.get("/auth/oidc/callback", params={"code": code, "state": state})
    assert sso_error(late) == "oidc.provider_unavailable"
    refused = await client.get(f"/auth/oidc/{provider['id']}/start")
    assert sso_error(refused) == "oidc.provider_unavailable"
    unknown = await client.get(f"/auth/oidc/{uuid.uuid4()}/start")
    assert sso_error(unknown) == "oidc.provider_unavailable"
    assert "syna_session" not in client.cookies


async def test_unreachable_provider_is_reported(api: Api, world: World) -> None:
    provider = await add_provider(world.owner)
    oidc.clear_caches()

    def down(request: httpx.Request) -> Response:
        raise httpx.ConnectError("down")

    original = oidc.transport
    oidc.transport = httpx.MockTransport(down)
    try:
        start = await api.client().get(f"/auth/oidc/{provider['id']}/start")
    finally:
        oidc.transport = original
    assert sso_error(start) == "oidc.provider_unreachable"


# --- Accounts without a password and two-step requirements ------------------


async def test_account_from_single_sign_on_has_no_password(
    api: Api, anonymous: AsyncClient, idp: FakeIdentityProvider, world: World
) -> None:
    provider = await add_provider(world.owner)
    client = api.client()
    assert sso_error(await sign_in(client, provider["id"], idp)) is None

    no_password = await anonymous.post(
        "/auth/login", json={"email": "nora@example.com", "password": ""}
    )
    unknown = await anonymous.post("/auth/login", json={"email": "x@example.com", "password": ""})
    assert no_password.json() == unknown.json()

    created = await client.post("/auth/me/password", json={"new_password": "now-a-password"})
    assert created.status_code == 204
    signed_in = await anonymous.post(
        "/auth/login", json={"email": "nora@example.com", "password": "now-a-password"}
    )
    assert signed_in.status_code == 200


async def test_single_sign_on_satisfies_a_two_step_requirement(
    api: Api, db: AsyncSession, idp: FakeIdentityProvider, world: World
) -> None:
    from .test_two_step import enrol

    provider = await add_provider(world.owner)
    await enrol(world.owner)
    url = f"/workspaces/{world.acme}/settings"
    assert (await world.owner.client.patch(url, json={"require_two_step": True})).status_code == 200

    # The editor's password session is held out; a session through the provider gets in.
    held = await world.editor.client.get(f"/workspaces/{world.acme}")
    assert held.json()["code"] == "workspace.two_step_required"
    sso_client = api.client()
    assert (
        sso_error(await sign_in(sso_client, provider["id"], idp, email=world.editor.email)) is None
    )
    assert (await sso_client.get(f"/workspaces/{world.acme}")).status_code == 200
    me = (await sso_client.get("/auth/me")).json()
    assert world.acme in [workspace["id"] for workspace in me["workspaces"]]
    # A token of an account with a password is still refused.
    token_client, _ = await api.token(Actor(sso_client, world.editor.id, world.editor.email))
    refused = await token_client.get(f"/workspaces/{world.acme}")
    assert refused.json()["code"] == "workspace.two_step_required"

    # The token of an account without a password signs in only through the provider.
    await db.execute(update(User).where(User.id == world.editor.id).values(password_hash=None))
    await db.commit()
    assert (await token_client.get(f"/workspaces/{world.acme}")).status_code == 200


async def test_identity_providers_on_private_addresses_are_refused_unless_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from syna.config import get_settings

    monkeypatch.setattr(oidc, "transport", None)
    oidc.clear_caches()
    for issuer in ("https://127.0.0.1", "https://10.0.0.5/realms/acme", "http://idp.example"):
        with pytest.raises(oidc.OidcError) as refused:
            await oidc.discover(issuer)
        assert refused.value.code == "oidc.provider_blocked", issuer

    # Allowed by the operator: the guard lets the request through (nothing answers here).
    monkeypatch.setattr(get_settings(), "oidc_allowed_hosts", ["127.0.0.1"])
    with pytest.raises(oidc.OidcError) as unreachable:
        await oidc.discover("http://127.0.0.1:9")
    assert unreachable.value.code == "oidc.provider_unreachable"
