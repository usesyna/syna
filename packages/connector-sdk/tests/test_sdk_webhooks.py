import pytest
from syna_connector_sdk import (
    WebhookRejectedError,
    WebhookRequest,
    WebhookResponse,
    WebhookResult,
    hmac_sha256,
    secrets_equal,
    verify_hmac_sha256,
)


def test_headers_are_case_insensitive():
    request = WebhookRequest(body=b"{}", headers={"X-Hub-Signature-256": "sha256=abc"})
    assert request.header("x-hub-signature-256") == "sha256=abc"
    assert request.header("X-HUB-SIGNATURE-256") == "sha256=abc"
    assert request.header("X-Missing") is None


def test_invalid_json_is_a_bad_request():
    with pytest.raises(WebhookRejectedError) as raised:
        WebhookRequest(body=b"not json").json()
    assert raised.value.status_code == 400


def test_signature_verification():
    signature = hmac_sha256("s3cret", b'{"a":1}')
    assert verify_hmac_sha256("s3cret", b'{"a":1}', signature)
    assert verify_hmac_sha256("s3cret", b'{"a":1}', signature.upper())
    assert not verify_hmac_sha256("s3cret", b'{"a":2}', signature)
    assert not verify_hmac_sha256("other", b'{"a":1}', signature)
    assert not verify_hmac_sha256("s3cret", b'{"a":1}', None)
    assert not verify_hmac_sha256("", b'{"a":1}', hmac_sha256("", b'{"a":1}'))


def test_shared_secret_comparison():
    assert secrets_equal("s3cret", "s3cret")
    assert not secrets_equal("s3cret", "S3cret")
    assert not secrets_equal("s3cret", None)
    assert not secrets_equal("", "")


def test_result_defaults_to_no_events():
    result = WebhookResult(delivery_id="d-1")
    assert result.events == ()
    assert WebhookResult(events=[]).delivery_id is None


def test_a_result_may_carry_the_answer_the_source_expects():
    plain = WebhookResult(delivery_id="d-1")
    challenge = WebhookResult(
        response=WebhookResponse(body='{"challenge": "abc"}', content_type="application/json")
    )
    assert plain.response is None
    assert challenge.events == ()
    assert (challenge.response.status_code, challenge.response.content_type) == (
        200,
        "application/json",
    )


def test_a_result_built_by_position_keeps_its_response():
    answer = WebhookResponse(body="ok")
    result = WebhookResult((), "d-1", answer)
    assert (result.delivery_id, result.response, result.replay_key) == ("d-1", answer, None)
