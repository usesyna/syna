"""How refusals of a Google API are explained, retried or raised."""

import pytest
from google_fakes import API, SA_CONFIG, SA_SECRETS, SCOPES, google, google_error
from syna_connector_google_common import GoogleClient, error_reasons
from syna_connector_google_common.testing import OAUTH_CONFIG, OAUTH_SECRETS, add_token
from syna_connector_sdk import (
    AuthenticationError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
)
from syna_connector_sdk.testing import MockSource


def api(*answers: dict) -> MockSource:
    source = MockSource()
    add_token(source)
    for answer in answers:
        source.add("GET", API, **answer)
    return source


async def call(source: MockSource, *, config=OAUTH_CONFIG, secrets=OAUTH_SECRETS, allow=()):
    sleeps: list[float] = []
    async with google(source, config, secrets, sleeps) as ctx:
        client = GoogleClient("Google Drive API", SCOPES)
        response = await client.request(ctx, "GET", API, allow=allow)
    return response, sleeps


async def test_api_not_enabled():
    source = api(
        {"status": 403, "json": google_error(403, "accessNotConfigured", detail="SERVICE_DISABLED")}
    )
    with pytest.raises(InvalidConfigurationError) as raised:
        await call(source)
    assert raised.value.message == (
        "The Google Drive API is not enabled in the Google Cloud project of these credentials."
    )
    assert "APIs & Services, Library" in raised.value.fix
    assert "Google Drive API" in raised.value.fix


async def test_missing_scope_with_oauth():
    source = api(
        {
            "status": 403,
            "json": google_error(
                403, "insufficientPermissions", detail="ACCESS_TOKEN_SCOPE_INSUFFICIENT"
            ),
        }
    )
    with pytest.raises(AuthenticationError) as raised:
        await call(source)
    assert "does not include the access Syna needs" in raised.value.message
    assert SCOPES[0] in raised.value.fix


async def test_missing_scope_with_delegation():
    source = api({"status": 403, "json": google_error(403, "insufficientPermissions")})
    with pytest.raises(AuthenticationError) as raised:
        await call(
            source, config={**SA_CONFIG, "impersonate": "ada@acme.example"}, secrets=SA_SECRETS
        )
    assert "Manage domain wide delegation" in raised.value.fix


async def test_domain_policy():
    source = api({"status": 403, "json": google_error(403, "domainPolicy")})
    with pytest.raises(PermissionLostError, match="Workspace administrator"):
        await call(source)


async def test_other_refusals_are_a_lost_permission():
    source = api({"status": 403, "json": google_error(403, "forbidden")})
    with pytest.raises(PermissionLostError):
        await call(source)


async def test_an_allowed_403_reaches_the_caller():
    source = api({"status": 403, "json": google_error(403, "cannotExportFile")})
    response, _ = await call(source, allow=(403,))
    assert error_reasons(response) == {"cannotExportFile"}


async def test_a_quota_refusal_is_retried_after_a_short_wait():
    source = api(
        {"status": 403, "json": google_error(403, "userRateLimitExceeded")},
        {"json": {"ok": True}},
    )
    response, sleeps = await call(source, allow=(403,))
    assert response.json() == {"ok": True}
    assert sleeps == [1.0]


async def test_a_lasting_quota_refusal_hands_over_to_the_engine():
    source = api({"status": 403, "json": google_error(403, "rateLimitExceeded")})
    with pytest.raises(RateLimitedError) as raised:
        await call(source)
    assert raised.value.retry_after == 60.0


async def test_429_with_retry_after_is_waited_out():
    source = api(
        {
            "status": 429,
            "json": google_error(429, "rateLimitExceeded"),
            "headers": {"Retry-After": "2"},
        },
        {"json": {"ok": True}},
    )
    response, sleeps = await call(source)
    assert response.json() == {"ok": True}
    assert sleeps == [2.0]


async def test_429_without_delay_hands_over_to_the_engine():
    source = api({"status": 429, "json": google_error(429, "RESOURCE_EXHAUSTED")})
    with pytest.raises(RateLimitedError):
        await call(source)


async def test_server_errors_are_retried_then_raised():
    recovered = api({"status": 503, "text": "unavailable"}, {"json": {"ok": True}})
    response, sleeps = await call(recovered)
    assert response.json() == {"ok": True}
    assert len(sleeps) == 1
    with pytest.raises(TransientError):
        await call(api({"status": 500, "text": "boom"}))


async def test_404_is_returned_when_allowed():
    response, _ = await call(
        api({"status": 404, "json": google_error(404, "notFound")}), allow=(404,)
    )
    assert response.status_code == 404


def test_error_reasons_tolerates_any_body():
    import httpx

    assert error_reasons(httpx.Response(403, text="<html>")) == set()
    assert error_reasons(httpx.Response(403, json={"error": "access_denied"})) == set()
    assert error_reasons(httpx.Response(403, json=google_error(403, "a", detail="B"))) == {"a", "B"}
