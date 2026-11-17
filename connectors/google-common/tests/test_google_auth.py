"""Access tokens: both sign-in methods, the cache, and what an admin is told on failure."""

import json

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from google_fakes import (
    API,
    SA_CONFIG,
    SA_SECRETS,
    SCOPES,
    Clock,
    bearer,
    form,
    google,
)
from pydantic import ValidationError
from syna_connector_google_common import TOKEN_URL, GoogleAuthConfig, GoogleClient
from syna_connector_google_common.testing import (
    OAUTH_CONFIG,
    OAUTH_SECRETS,
    SERVICE_ACCOUNT_EMAIL,
    add_token,
    jwt_parts,
    private_key,
    service_account_key,
)
from syna_connector_sdk import AuthenticationError, InvalidConfigurationError
from syna_connector_sdk.testing import MockSource


def drive(clock: Clock | None = None, *, requires_user: bool = False) -> GoogleClient:
    return GoogleClient(
        "Google Drive API", SCOPES, requires_user=requires_user, clock=clock or Clock()
    )


def about() -> MockSource:
    source = MockSource()
    source.add("GET", API, json={"user": {"displayName": "Ada"}})
    return source


async def call(client: GoogleClient, source: MockSource, config: dict, secrets: dict) -> list:
    sleeps: list[float] = []
    async with google(source, config, secrets, sleeps) as ctx:
        await client.request(ctx, "GET", API)
    return sleeps


async def test_service_account_signs_an_rs256_assertion():
    source = about()
    add_token(source, token="ya29.from-jwt")
    clock = Clock()
    await call(drive(clock), source, SA_CONFIG, SA_SECRETS)

    token_request, api_request = source.requests
    assert str(token_request.url) == TOKEN_URL
    fields = form(token_request)
    assert fields["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    header, claims, signed, signature = jwt_parts(fields["assertion"])
    assert header == {"alg": "RS256", "typ": "JWT", "kid": "0123456789abcdef"}
    assert claims == {
        "iss": SERVICE_ACCOUNT_EMAIL,
        "scope": SCOPES[0],
        "aud": TOKEN_URL,
        "iat": int(clock.now),
        "exp": int(clock.now) + 3600,
    }
    private_key().public_key().verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    assert bearer(api_request) == "ya29.from-jwt"


async def test_service_account_acting_as_a_user():
    source = about()
    add_token(source)
    await call(drive(), source, {**SA_CONFIG, "impersonate": " Ada@Acme.example "}, SA_SECRETS)
    _, claims, _, _ = jwt_parts(form(source.requests[0])["assertion"])
    assert claims["sub"] == "ada@acme.example"


async def test_oauth_uses_the_refresh_token_grant():
    source = about()
    add_token(source, token="ya29.from-refresh")
    await call(drive(), source, OAUTH_CONFIG, OAUTH_SECRETS)
    assert form(source.requests[0]) == {
        "grant_type": "refresh_token",
        "client_id": OAUTH_CONFIG["client_id"],
        "client_secret": OAUTH_SECRETS["client_secret"],
        "refresh_token": OAUTH_SECRETS["refresh_token"],
    }
    assert bearer(source.requests[1]) == "ya29.from-refresh"
    # Secrets travel in the body, never in a URL.
    assert all(OAUTH_SECRETS["refresh_token"] not in str(r.url) for r in source.requests)


@pytest.mark.parametrize(
    ("config", "secrets"), [(SA_CONFIG, SA_SECRETS), (OAUTH_CONFIG, OAUTH_SECRETS)]
)
async def test_the_token_is_cached_until_it_nearly_expires(config, secrets):
    clock = Clock()
    client = drive(clock)
    source = about()
    source.add("POST", TOKEN_URL, json={"access_token": "first", "expires_in": 3600})
    source.add("POST", TOKEN_URL, json={"access_token": "second", "expires_in": 3600})

    await call(client, source, config, secrets)
    clock.now += 3000
    await call(client, source, config, secrets)
    clock.now += 541  # within the last minute of the first token
    await call(client, source, config, secrets)

    used = [bearer(r) for r in source.requests if r.url.host == "www.googleapis.com"]
    assert used == ["first", "first", "second"]


async def test_tokens_are_kept_apart_per_credentials():
    client = drive()
    source = about()
    source.add("POST", TOKEN_URL, json={"access_token": "ada", "expires_in": 3600})
    source.add("POST", TOKEN_URL, json={"access_token": "grace", "expires_in": 3600})
    await call(client, source, OAUTH_CONFIG, OAUTH_SECRETS)
    await call(client, source, OAUTH_CONFIG, {**OAUTH_SECRETS, "refresh_token": "1//grace"})
    await call(client, source, OAUTH_CONFIG, OAUTH_SECRETS)
    used = [bearer(r) for r in source.requests if r.url.host == "www.googleapis.com"]
    assert used == ["ada", "grace", "ada"]


async def test_a_refused_token_is_renewed_once():
    source = MockSource()
    source.add("POST", TOKEN_URL, json={"access_token": "stale", "expires_in": 3600})
    source.add("POST", TOKEN_URL, json={"access_token": "fresh", "expires_in": 3600})
    source.add("GET", API, status=401, json={"error": {"code": 401, "status": "UNAUTHENTICATED"}})
    source.add("GET", API, json={"user": {}})
    await call(drive(), source, OAUTH_CONFIG, OAUTH_SECRETS)
    used = [bearer(r) for r in source.requests if r.url.host == "www.googleapis.com"]
    assert used == ["stale", "fresh"]


async def test_a_token_refused_twice_asks_to_authorize_again():
    source = MockSource()
    add_token(source)
    source.add("GET", API, status=401, json={"error": {"code": 401}})
    with pytest.raises(AuthenticationError) as raised:
        await call(drive(), source, OAUTH_CONFIG, OAUTH_SECRETS)
    assert (
        raised.value.message
        == "Google refused the access of this connection to the Google Drive API."
    )
    assert "Authorize Syna again" in raised.value.fix


def token_refusal(status: int, error: str, description: str = "") -> MockSource:
    source = MockSource()
    source.add(
        "POST", TOKEN_URL, status=status, json={"error": error, "error_description": description}
    )
    return source


async def refused(source: MockSource, config: dict, secrets: dict) -> AuthenticationError:
    with pytest.raises(AuthenticationError) as raised:
        await call(drive(), source, config, secrets)
    return raised.value


async def test_revoked_refresh_token():
    error = await refused(
        token_refusal(400, "invalid_grant", "Token has been expired or revoked."),
        OAUTH_CONFIG,
        OAUTH_SECRETS,
    )
    assert (
        error.message == "The Google authorization of this connection was revoked or has expired."
    )
    assert "Authorize Syna again" in error.fix
    assert "7 days" in error.fix


async def test_deleted_service_account_key():
    error = await refused(
        token_refusal(400, "invalid_grant", "Invalid JWT Signature."), SA_CONFIG, SA_SECRETS
    )
    assert error.message.startswith("Google refused the service account key")
    assert "Create new key (JSON)" in error.fix


async def test_unknown_user_to_act_as():
    error = await refused(
        token_refusal(400, "invalid_grant", "Invalid email or User ID"),
        {**SA_CONFIG, "impersonate": "nobody@acme.example"},
        SA_SECRETS,
    )
    assert error.message == (
        "Google does not know the user nobody@acme.example the service account should act as."
    )


async def test_missing_domain_wide_delegation_names_the_client_and_scopes():
    error = await refused(
        token_refusal(401, "unauthorized_client", "Client is unauthorized"),
        {**SA_CONFIG, "impersonate": "ada@acme.example"},
        SA_SECRETS,
    )
    assert "not allowed to act as users" in error.message
    assert "Manage domain wide delegation" in error.fix
    assert "109876543210987654321" in error.fix
    assert SCOPES[0] in error.fix


async def test_wrong_oauth_client():
    error = await refused(token_refusal(401, "invalid_client"), OAUTH_CONFIG, OAUTH_SECRETS)
    assert error.message == "Google does not recognize the OAuth client ID and secret."
    assert "Credentials" in error.fix


async def test_an_unknown_refusal_keeps_its_code_only():
    error = await refused(
        token_refusal(400, "something_new", "secret detail"), OAUTH_CONFIG, OAUTH_SECRETS
    )
    assert error.message == "Google refused to sign in with these credentials (something_new)."
    assert "secret detail" not in error.message


async def test_token_endpoint_outage_is_retried():
    source = about()
    source.add("POST", TOKEN_URL, status=503, text="unavailable")
    source.add("POST", TOKEN_URL, json={"access_token": "ok", "expires_in": 3600})
    sleeps = await call(drive(), source, OAUTH_CONFIG, OAUTH_SECRETS)
    assert len(sleeps) == 1
    assert bearer(source.requests[-1]) == "ok"


async def test_incomplete_oauth_settings_name_what_is_missing():
    with pytest.raises(InvalidConfigurationError) as raised:
        await call(drive(), MockSource(), {"auth": "oauth"}, {"client_secret": "x"})
    assert raised.value.message == (
        "The OAuth sign-in is incomplete: client_id, refresh_token missing."
    )


@pytest.mark.parametrize(
    "key",
    [
        "",
        "not json",
        json.dumps({"type": "service_account", "client_email": "a@b.c"}),
        json.dumps({"type": "service_account", "client_email": "a@b.c", "private_key": "nope"}),
        json.dumps({**json.loads(service_account_key()), "type": "authorized_user"}),
    ],
)
async def test_unusable_service_account_keys(key):
    with pytest.raises(InvalidConfigurationError) as raised:
        await call(drive(), MockSource(), SA_CONFIG, {"service_account_json": key})
    assert "service account key" in raised.value.message


async def test_a_service_account_must_act_as_a_user_when_required():
    with pytest.raises(InvalidConfigurationError) as raised:
        await call(drive(requires_user=True), MockSource(), SA_CONFIG, SA_SECRETS)
    assert "Act as user" in raised.value.fix


def test_settings_are_validated():
    config = GoogleAuthConfig(auth="oauth", client_id="  ", impersonate="")
    assert (config.client_id, config.impersonate) == (None, None)
    with pytest.raises(ValidationError):
        GoogleAuthConfig(auth="service_account", impersonate="not an email")
    with pytest.raises(ValidationError):
        GoogleAuthConfig(auth="password")
