import pytest
from pydantic import ValidationError
from syna_connector_email import EmailConfig, EmailConnector
from syna_connector_sdk.testing import ConnectorTester


async def test_the_connection_is_ready_without_credentials() -> None:
    result = await ConnectorTester(EmailConnector(), config={}).check()

    assert result.ok


def test_an_empty_list_knows_nobody_and_a_wildcard_everyone() -> None:
    assert not EmailConfig().allows("anyone@example.com")
    assert not EmailConfig().allows(None)
    assert EmailConfig(allowed_senders=["*@*"]).allows("anyone@example.com")


def test_a_domain_is_matched_after_the_last_at_sign() -> None:
    config = EmailConfig(allowed_senders=["ada@*", "*@partner.example"])

    assert config.allows("ada@anywhere.example")
    assert not config.allows("ada@partner.example@evil.example")
    assert config.allows('"x@evil.example"@partner.example')
    assert not config.allows("@partner.example")


def test_senders_match_by_address_or_by_domain_ignoring_case() -> None:
    config = EmailConfig(allowed_senders=["Ada@Example.com", "*@partner.example"])

    assert config.allowed_senders == ["ada@example.com", "*@partner.example"]
    assert config.allows("ADA@example.com")
    assert config.allows("bob@partner.example")
    assert not config.allows("bob@example.com")
    assert not config.allows("bob@partner.example.evil")
    assert not config.allows(None)


def test_a_sender_must_look_like_an_address() -> None:
    with pytest.raises(ValidationError):
        EmailConfig(allowed_senders=["example.com"])
    with pytest.raises(ValidationError):
        EmailConfig(unknown_senders="drop")
