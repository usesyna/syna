from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorContract, MockSource
from syna_connector_transcripts import TranscriptsConnector
from transcripts_fakes import (
    FATHOM_CONFIG,
    FATHOM_SECRETS,
    FIREFLIES_CONFIG,
    FIREFLIES_SECRETS,
    GENERIC_CONFIG,
    GENERIC_SECRETS,
    Fathom,
    Fireflies,
    fathom_meeting,
    fathom_signed,
    fireflies_signed,
    fireflies_transcript,
    generic_signed,
)


class TestFathomContract(ConnectorContract):
    connector = TranscriptsConnector()
    config = FATHOM_CONFIG
    secrets = FATHOM_SECRETS

    def source(self) -> MockSource:
        return Fathom([fathom_meeting(1), fathom_meeting(2, "2026-03-06T10:00:00Z")]).source

    def webhook_request(self) -> WebhookRequest:
        return fathom_signed(fathom_meeting(3))


class TestFirefliesContract(ConnectorContract):
    connector = TranscriptsConnector()
    config = FIREFLIES_CONFIG
    secrets = FIREFLIES_SECRETS

    def source(self) -> MockSource:
        return Fireflies([fireflies_transcript(1), fireflies_transcript(2)]).source

    def webhook_request(self) -> WebhookRequest:
        return fireflies_signed({"event": "meeting.transcribed", "meeting_id": "ff1"})


class TestGenericContract(ConnectorContract):
    connector = TranscriptsConnector()
    config = GENERIC_CONFIG
    secrets = GENERIC_SECRETS

    def test_pull_contract(self) -> None:
        """The generic provider has nothing to pull: see test_transcripts_generic."""

    def webhook_request(self) -> WebhookRequest:
        payload = {
            "title": "Call",
            "started_at": "2026-03-05T09:00:00Z",
            "segments": [{"text": "hi"}],
        }
        return generic_signed(payload)
