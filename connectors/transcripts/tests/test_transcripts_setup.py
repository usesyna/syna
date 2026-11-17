import httpx
import pytest
from pydantic import ValidationError
from syna_connector_sdk import AuthenticationError
from syna_connector_transcripts import TranscriptsConfig, TranscriptsConnector, TranscriptsSecrets
from transcripts_fakes import (
    FATHOM_CONFIG,
    FATHOM_SECRETS,
    FIREFLIES_CONFIG,
    FIREFLIES_SECRETS,
    GENERIC_CONFIG,
    GENERIC_SECRETS,
    Fathom,
    Fireflies,
    connect_with,
)


def test_manifest_describes_the_setup_form():
    described = TranscriptsConnector.manifest.describe()
    assert described["key"] == "transcripts"
    assert described["capabilities"] == ["pull", "webhook"]
    assert described["discovery_field"] is None
    config = described["config_schema"]
    assert config["required"] == ["provider"]
    assert config["properties"]["provider"]["enum"] == ["fathom", "fireflies", "generic"]
    assert described["secrets_schema"].get("required") is None
    assert TranscriptsConnector.actions() == ()


def test_configuration_is_validated():
    assert TranscriptsConfig(provider="fathom").authentication == "signature"
    for bad in ({}, {"provider": "zoom"}, {"provider": "generic", "authentication": "basic"}):
        with pytest.raises(ValidationError):
            TranscriptsConfig(**bad)
    with pytest.raises(ValidationError):
        TranscriptsConfig(provider="generic", max_payload_bytes=0)
    assert TranscriptsSecrets().api_key is None


async def test_check_of_fathom_confirms_the_key_and_suggests_the_webhook():
    fathom = Fathom()
    run = connect_with(fathom.source, FATHOM_CONFIG, {"api_key": FATHOM_SECRETS["api_key"]})
    result = await run.check()
    assert result.ok
    assert result.message == (
        "Connected to Fathom. Meetings of the account can be read. "
        "Save the webhook secret to receive new meetings from Fathom as they are ready."
    )
    assert fathom.source.requests[0].headers["X-Api-Key"] == FATHOM_SECRETS["api_key"]
    run.assert_no_secret_leaked(result)

    complete = await connect_with(Fathom().source, FATHOM_CONFIG, FATHOM_SECRETS).check()
    assert complete.message == "Connected to Fathom. Meetings of the account can be read."


async def test_check_of_fathom_explains_a_bad_or_missing_key():
    fathom = Fathom()
    fathom.source._routes[0].handler = lambda request: httpx.Response(401)
    result = await connect_with(fathom.source, FATHOM_CONFIG, FATHOM_SECRETS).check()
    assert not result.ok
    assert result.message == "Fathom rejected the API key: it is wrong or it was revoked."
    assert "Settings, API Access" in result.fix

    missing = await connect_with(Fathom().source, FATHOM_CONFIG, {}).check()
    assert not missing.ok
    assert missing.message == "Fathom needs an API key to read meetings."


async def test_check_of_fireflies_names_the_account():
    result = await connect_with(Fireflies().source, FIREFLIES_CONFIG, FIREFLIES_SECRETS).check()
    assert result.ok
    assert result.message == "Connected to Fireflies as Alice. Meetings of the account can be read."


async def test_check_of_fireflies_explains_a_bad_key():
    service = Fireflies()
    service.errors.append({"code": "auth_failed", "message": "nope"})
    result = await connect_with(service.source, FIREFLIES_CONFIG, FIREFLIES_SECRETS).check()
    assert not result.ok
    assert result.message == "Fireflies rejected the API key: it is wrong or it was revoked."
    assert "Integrations, Fireflies API" in result.fix


@pytest.mark.parametrize("authentication", ["signature", "bearer"])
async def test_check_of_the_generic_provider_says_how_to_send(authentication):
    run = connect_with(None, GENERIC_CONFIG, GENERIC_SECRETS, authentication=authentication)
    result = await run.check()
    assert result.ok
    expected = "Authorization header" if authentication == "bearer" else "X-Syna-Signature"
    assert expected in result.message


async def test_check_of_the_generic_provider_needs_a_long_secret():
    for secrets in ({}, {"webhook_secret": "short"}):
        result = await connect_with(None, GENERIC_CONFIG, secrets).check()
        assert not result.ok
        assert "at least 16 characters" in result.fix


async def test_a_rejected_key_stops_a_sync_with_the_same_explanation():
    fathom = Fathom()
    fathom.source._routes[0].handler = lambda request: httpx.Response(401)
    with pytest.raises(AuthenticationError, match="Fathom rejected the API key"):
        await connect_with(fathom.source, FATHOM_CONFIG, FATHOM_SECRETS).pull()
