import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from syna_connector_sdk import WebhookRejectedError, WebhookRequest, hmac_sha256
from syna_connector_sdk.testing import ConnectorContract, ConnectorTester, webhook_request
from syna_connector_webhook import WebhookConnector

SECRET = "0123456789abcdef-shared"
SECRETS = {"secret": SECRET}
PAYLOAD = {
    "external_id": "deploy-481",
    "title": "Deploy 481 finished",
    "body": "Version **2.4.1** is live in production.",
    "url": "https://ci.example.com/deploys/481",
    "occurred_at": "2026-03-01T09:30:00Z",
    "metadata": {"environment": "production", "duration_seconds": 312},
}


def receiver(**config) -> ConnectorTester:
    return ConnectorTester(WebhookConnector(), config=config, secrets=SECRETS)


def signed(payload, **headers: str) -> WebhookRequest:
    return webhook_request(
        payload, headers=headers, secret=SECRET, signature_header="X-Syna-Signature"
    )


def bearer(payload, token: str = SECRET, **headers: str) -> WebhookRequest:
    return webhook_request(payload, headers={"Authorization": f"Bearer {token}", **headers})


async def item_from(payload, **config):
    result = await receiver(**config).webhook(signed(payload))
    (event,) = result.events
    return event.item


def test_manifest_is_webhook_only_with_safe_defaults():
    described = WebhookConnector.manifest.describe()
    assert described["capabilities"] == ["webhook"]
    config = described["config_schema"]["properties"]
    assert config["authentication"]["default"] == "signature"
    assert config["authentication"]["enum"] == ["signature", "bearer"]
    assert config["max_payload_bytes"]["default"] == 1_048_576
    mapping = described["config_schema"]["$defs"]["FieldMapping"]["properties"]
    assert {name: field["default"] for name, field in mapping.items()} == {
        "title": "title",
        "body": "body",
        "external_id": "external_id",
        "url": "url",
        "occurred_at": "occurred_at",
        "metadata": "metadata",
    }
    assert described["secrets_schema"]["properties"]["secret"]["minLength"] == 16


async def test_signed_request_becomes_an_item():
    run = receiver()
    result = await run.webhook(signed(PAYLOAD))
    (event,) = result.events
    item = event.item
    assert item.external_id == "deploy-481"
    assert item.type == "document"
    assert item.title == "Deploy 481 finished"
    assert item.body == "Version **2.4.1** is live in production."
    assert item.url == "https://ci.example.com/deploys/481"
    assert item.created_at == item.updated_at == datetime(2026, 3, 1, 9, 30, tzinfo=UTC)
    assert item.metadata == {"environment": "production", "duration_seconds": 312}
    assert result.delivery_id is None
    run.assert_no_secret_leaked(result)


async def test_signature_may_carry_the_sha256_prefix():
    body = json.dumps(PAYLOAD).encode()
    request = WebhookRequest(
        body=body, headers={"x-syna-signature": "sha256=" + hmac_sha256(SECRET, body)}
    )
    assert len((await receiver().webhook(request)).events) == 1


async def test_custom_signature_header():
    request = webhook_request(PAYLOAD, secret=SECRET, signature_header="X-Hub-Signature-256")
    run = receiver(signature_header="X-Hub-Signature-256")
    assert len((await run.webhook(request)).events) == 1
    with pytest.raises(WebhookRejectedError):
        await receiver().webhook(request)


@pytest.mark.parametrize(
    "request_",
    [
        webhook_request(PAYLOAD),
        webhook_request(
            PAYLOAD, secret="another-secret-value", signature_header="X-Syna-Signature"
        ),
        webhook_request(PAYLOAD, headers={"X-Syna-Signature": ""}),
        bearer(PAYLOAD),
        WebhookRequest(
            body=json.dumps({**PAYLOAD, "title": "Forged"}).encode(),
            headers=signed(PAYLOAD).headers,
        ),
    ],
    ids=["unsigned", "wrong-secret", "empty-signature", "bearer-in-signature-mode", "tampered"],
)
async def test_unauthenticated_requests_are_rejected(request_):
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(request_)
    assert raised.value.status_code == 401
    assert raised.value.fix


async def test_bearer_authentication():
    run = receiver(authentication="bearer")
    result = await run.webhook(bearer(PAYLOAD))
    assert result.events[0].item.external_id == "deploy-481"
    lowercase = webhook_request(PAYLOAD, headers={"authorization": f"bearer {SECRET}"})
    assert len((await run.webhook(lowercase)).events) == 1
    run.assert_no_secret_leaked(result)


@pytest.mark.parametrize(
    "request_",
    [
        webhook_request(PAYLOAD),
        bearer(PAYLOAD, token="0123456789abcdef-guess"),
        bearer(PAYLOAD, token=""),
        webhook_request(PAYLOAD, headers={"Authorization": f"Basic {SECRET}"}),
        webhook_request(PAYLOAD, headers={"Authorization": SECRET}),
        signed(PAYLOAD),
    ],
    ids=["none", "wrong-token", "empty-token", "basic", "no-scheme", "signature-in-bearer-mode"],
)
async def test_bearer_mode_rejects_anything_but_the_secret(request_):
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver(authentication="bearer").webhook(request_)
    assert raised.value.status_code == 401


async def test_payload_size_limit_applies_before_anything_else():
    oversized = webhook_request({"title": "x" * 200})
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver(max_payload_bytes=100).webhook(oversized)
    assert raised.value.status_code == 413
    assert "100 bytes" in raised.value.message

    exact = signed({"title": "ok"})
    run = receiver(max_payload_bytes=len(exact.body))
    assert len((await run.webhook(exact)).events) == 1


@pytest.mark.parametrize(
    ("body", "status"),
    [(b"not json", 400), (b"[1, 2]", 422), (b'"text"', 422), (b"{}", 422)],
)
async def test_authentic_but_unusable_payloads_are_refused(body, status):
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver().webhook(signed(body))
    assert raised.value.status_code == status


async def test_missing_title_and_body_names_the_mapped_fields():
    with pytest.raises(WebhookRejectedError) as raised:
        await receiver(mapping={"title": "subject"}).webhook(signed({"title": "ignored"}))
    assert "'subject' and 'body'" in raised.value.message
    assert "field mapping" in raised.value.fix


async def test_minimal_payloads():
    only_title = await item_from({"title": "Server restarted"})
    assert (only_title.title, only_title.body) == ("Server restarted", "")
    assert only_title.url is None
    assert only_title.created_at is None
    assert only_title.metadata == {}

    only_body = await item_from({"body": "First line\nSecond line " + "x" * 200})
    assert only_body.title == "First line"
    long_line = await item_from({"body": "y" * 300})
    assert long_line.title == "y" * 120
    assert long_line.body == "y" * 300


async def test_identifier_falls_back_to_the_content():
    payload = {"title": "Server restarted"}
    digest = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
    first = await item_from(payload)
    again = await item_from(payload)
    other = await item_from({"title": "Server stopped"})
    assert first.external_id == again.external_id == f"sha256:{digest}"
    assert other.external_id != first.external_id
    assert (await item_from({"title": "T", "external_id": 481})).external_id == "481"
    assert (await item_from({"title": "T", "external_id": ""})).external_id.startswith("sha256:")
    assert (await item_from({"title": "T", "external_id": True})).external_id.startswith("sha256:")


async def test_custom_mapping_reaches_nested_values():
    payload = {
        "event": {"id": "evt_9", "summary": "Invoice paid", "at": 1772357400},
        "data": {
            "lines": [{"text": "Invoice 2026-031 was paid."}],
            "links": {"self": "https://x.test/i/31"},
        },
        "context": {"customer": "ACME"},
    }
    item = await item_from(
        payload,
        mapping={
            "external_id": "event.id",
            "title": "event.summary",
            "body": "data.lines.0.text",
            "url": "data.links.self",
            "occurred_at": "event.at",
            "metadata": "context",
        },
    )
    assert item.external_id == "evt_9"
    assert item.title == "Invoice paid"
    assert item.body == "Invoice 2026-031 was paid."
    assert item.url == "https://x.test/i/31"
    assert item.created_at == datetime.fromtimestamp(1772357400, UTC)
    assert item.metadata == {"customer": "ACME"}


async def test_values_of_unexpected_types_are_handled():
    item = await item_from(
        {
            "title": 404,
            "body": {"error": "not found"},
            "url": "javascript:alert(1)",
            "metadata": ["not", "an", "object"],
        }
    )
    assert item.title == "404"
    assert json.loads(item.body) == {"error": "not found"}
    assert item.url is None
    assert item.metadata == {}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-03-01T09:30:00Z", datetime(2026, 3, 1, 9, 30, tzinfo=UTC)),
        (
            "2026-03-01T10:30:00+01:00",
            datetime(2026, 3, 1, 10, 30, tzinfo=timezone(timedelta(hours=1))),
        ),
        ("2026-03-01T09:30:00", datetime(2026, 3, 1, 9, 30, tzinfo=UTC)),
        ("2026-03-01", datetime(2026, 3, 1, tzinfo=UTC)),
        (1772357400, datetime(2026, 3, 1, 9, 30, tzinfo=UTC)),
        (1772357400.5, datetime(2026, 3, 1, 9, 30, 0, 500000, tzinfo=UTC)),
    ],
)
async def test_dates_are_read_in_common_formats(value, expected):
    item = await item_from({"title": "T", "occurred_at": value})
    assert item.updated_at == expected


@pytest.mark.parametrize("value", ["yesterday", True, [2026, 3, 1], 1e30])
async def test_unreadable_date_is_refused(value):
    with pytest.raises(WebhookRejectedError) as raised:
        await item_from({"title": "T", "occurred_at": value})
    assert raised.value.status_code == 422
    assert "'occurred_at' is not a date" in raised.value.message


async def test_delivery_header_enables_replay_protection():
    run = receiver()
    request = signed(PAYLOAD, **{"X-Syna-Delivery": "d-1"})
    first = await run.webhook(request)
    replay = await run.webhook(request)
    assert first.delivery_id == "d-1"
    assert len(first.events) == 1
    assert replay.events == ()
    assert run.replayed == ["d-1"]

    custom = receiver(delivery_header="Idempotency-Key")
    result = await custom.webhook(signed(PAYLOAD, **{"Idempotency-Key": "k-7"}))
    assert result.delivery_id == "k-7"


async def test_check_explains_how_to_send():
    signature = await receiver().check()
    assert signature.ok
    assert "X-Syna-Signature" in signature.message
    token = await receiver(authentication="bearer").check()
    assert "Authorization header" in token.message


async def test_a_short_secret_is_refused():
    run = ConnectorTester(WebhookConnector(), secrets={"secret": "too-short"})
    result = await run.check()
    assert not result.ok
    assert "at least 16 characters" in result.message
    assert "too-short" not in result.message


async def test_invalid_settings_are_refused():
    for config in (
        {"authentication": "none"},
        {"max_payload_bytes": 0},
        {"mapping": {"title": " "}},
    ):
        result = await receiver(**config).check()
        assert not result.ok


class TestContract(ConnectorContract):
    connector = WebhookConnector()
    secrets = SECRETS

    def webhook_request(self) -> WebhookRequest:
        return signed(PAYLOAD)
