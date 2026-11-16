import logging
import time
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
from sdk_sample import NotesConnector
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
    open_context,
)

MANIFEST = NotesConnector.manifest
URL = "https://notes.test/things"


class Source:
    """Answers with the queued responses in order and records what it was asked."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def context(self, **kwargs):
        kwargs.setdefault("secrets", {"token": "t0ken-value"})
        return open_context(
            MANIFEST, transport=httpx.MockTransport(self), sleep=self.sleep, **kwargs
        )


async def test_invalid_configuration_names_the_field_without_echoing_input():
    with pytest.raises(InvalidConfigurationError) as raised:
        async with open_context(MANIFEST, secrets={"token": ["hunter2-secret"]}):
            pass
    assert "token" in raised.value.message
    assert "hunter2-secret" not in raised.value.message
    assert raised.value.fix


async def test_missing_secrets_are_an_invalid_configuration():
    with pytest.raises(InvalidConfigurationError, match="secrets"):
        async with open_context(MANIFEST):
            pass


async def test_context_exposes_validated_models_and_cursor():
    source = Source()
    async with source.context(config={"notebooks": ["a"]}, cursor={"after": 3}) as ctx:
        assert ctx.config.notebooks == ["a"]
        assert ctx.secrets.token.get_secret_value() == "t0ken-value"
        assert ctx.cursor == {"after": 3}
        assert ctx.http.timeout.read == 30.0
        assert "t0ken-value" not in repr(ctx)


async def test_server_errors_are_retried_with_backoff():
    source = Source(httpx.Response(502), httpx.ConnectError("down"), httpx.Response(200))
    async with source.context() as ctx:
        response = await ctx.request("GET", URL)
    assert response.status_code == 200
    assert len(source.sleeps) == 2
    assert 0.5 <= source.sleeps[0] <= 1.0
    assert 1.0 <= source.sleeps[1] <= 2.0


async def test_persistent_failure_becomes_a_transient_error():
    source = Source(*[httpx.Response(503)] * 4)
    async with source.context() as ctx:
        with pytest.raises(TransientError) as raised:
            await ctx.request("GET", URL)
    assert raised.value.retryable
    assert len(source.requests) == 4


async def test_writes_are_not_repeated():
    source = Source(httpx.Response(502))
    async with source.context() as ctx:
        with pytest.raises(TransientError):
            await ctx.request("POST", URL, json={"title": "x"})
    assert len(source.requests) == 1
    assert source.sleeps == []


async def test_short_rate_limit_is_waited_out():
    source = Source(httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200))
    async with source.context() as ctx:
        response = await ctx.request("POST", URL)
    assert response.status_code == 200
    assert source.sleeps == [7.0]


async def test_long_rate_limit_is_handed_to_the_engine():
    reset = int(time.time()) + 1800
    source = Source(
        httpx.Response(403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
    )
    async with source.context() as ctx:
        with pytest.raises(RateLimitedError) as raised:
            await ctx.request("GET", URL)
    assert 1790 <= raised.value.retry_after <= 1802
    assert raised.value.retryable
    assert source.sleeps == []


@pytest.mark.parametrize(
    "format_reset",
    [
        lambda moment: str(int(moment.timestamp())),
        lambda moment: moment.isoformat(),
        lambda moment: moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        lambda moment: moment.astimezone(timezone(timedelta(hours=2))).isoformat(),
    ],
    ids=["epoch", "iso-offset", "iso-z", "iso-other-zone"],
)
async def test_rate_limit_reset_accepts_epoch_and_iso_8601(format_reset):
    moment = datetime.now(UTC) + timedelta(seconds=1800)
    headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": format_reset(moment)}
    source = Source(httpx.Response(403, headers=headers))
    async with source.context() as ctx:
        with pytest.raises(RateLimitedError) as raised:
            await ctx.request("GET", URL)
    assert 1790 <= raised.value.retry_after <= 1803


async def test_rate_limit_with_unreadable_reset_uses_a_default_delay():
    headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "soon"}
    source = Source(httpx.Response(403, headers=headers))
    async with source.context(max_rate_limit_wait=5) as ctx:
        with pytest.raises(RateLimitedError) as raised:
            await ctx.request("GET", URL)
    assert raised.value.retry_after == 60.0


async def test_rate_limit_without_hint_uses_a_default_delay():
    source = Source(httpx.Response(429))
    async with source.context(max_rate_limit_wait=5) as ctx:
        with pytest.raises(RateLimitedError) as raised:
            await ctx.request("GET", URL)
    assert raised.value.retry_after == 60.0


async def test_endless_rate_limit_gives_up():
    source = Source(*[httpx.Response(429, headers={"Retry-After": "1"})] * 4)
    async with source.context() as ctx:
        with pytest.raises(RateLimitedError):
            await ctx.request("GET", URL)
    assert source.sleeps == [1.0, 1.0, 1.0]


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, AuthenticationError), (403, PermissionLostError), (404, ConnectorError)],
)
async def test_client_errors_are_mapped(status, error):
    source = Source(httpx.Response(status))
    async with source.context() as ctx:
        with pytest.raises(error) as raised:
            await ctx.request("GET", URL, params={"api_key": "t0ken-value"})
    assert type(raised.value) is error
    assert "t0ken-value" not in raised.value.message
    assert len(source.requests) == 1


async def test_allowed_statuses_are_returned():
    source = Source(httpx.Response(404))
    async with source.context() as ctx:
        response = await ctx.request("GET", URL, allow=(404,))
    assert response.status_code == 404


async def test_rate_limit_wins_over_an_allowed_status():
    limited = httpx.Response(403, headers={"X-RateLimit-Remaining": "0", "Retry-After": "2"})
    source = Source(limited, httpx.Response(403))
    async with source.context() as ctx:
        response = await ctx.request("GET", URL, allow=(403,))
    assert response.status_code == 403
    assert source.sleeps == [2.0]


async def test_paginate_follows_link_headers():
    source = Source(
        httpx.Response(200, json=[1], headers={"Link": f'<{URL}?page=2>; rel="next"'}),
        httpx.Response(200, json=[2]),
    )
    async with source.context() as ctx:
        pages = [r.json() async for r in ctx.paginate(URL, params={"per_page": 1})]
    assert pages == [[1], [2]]
    assert [str(r.url) for r in source.requests] == [f"{URL}?per_page=1", f"{URL}?page=2"]


async def test_paginate_with_a_token_in_the_body():
    source = Source(
        httpx.Response(200, json={"items": [1], "next": "abc"}),
        httpx.Response(200, json={"items": [2], "next": None}),
    )

    def next_page(response: httpx.Response):
        token = response.json()["next"]
        return {"cursor": token} if token else None

    async with source.context() as ctx:
        pages = ctx.paginate(URL, params={"limit": 1}, next_page=next_page)
        items = [r.json()["items"] async for r in pages]
    assert items == [[1], [2]]
    assert str(source.requests[1].url) == f"{URL}?limit=1&cursor=abc"


async def test_logger_masks_secret_values(caplog):
    source = Source()
    with caplog.at_level(logging.DEBUG):
        async with source.context() as ctx:
            ctx.logger.info("calling with %s", "t0ken-value")
            ctx.logger.warning("header Bearer t0ken-value rejected")
    assert "t0ken-value" not in caplog.text
    assert "calling with ***" in caplog.text
    assert caplog.records[0].name == "syna.connectors.notes"
