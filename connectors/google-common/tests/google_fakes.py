"""A context around a mocked Google, for testing the shared sign-in and request code."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs

import httpx
from syna_connector_google_common import GoogleAuthConfig, GoogleAuthSecrets
from syna_connector_google_common.testing import service_account_key
from syna_connector_sdk import Context, Manifest, open_context
from syna_connector_sdk.testing import MockSource

API = "https://www.googleapis.com/drive/v3/about"
SCOPES = ("https://www.googleapis.com/auth/drive.readonly",)
SA_CONFIG = {"auth": "service_account"}
SA_SECRETS = {"service_account_json": service_account_key()}

MANIFEST = Manifest(
    key="google_test",
    name="Google test",
    description="Exercises the shared Google code.",
    version="0.0.0",
    config_model=GoogleAuthConfig,
    secrets_model=GoogleAuthSecrets,
    capabilities=frozenset(),
)


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@asynccontextmanager
async def google(
    source: MockSource, config: dict[str, Any], secrets: dict[str, Any], sleeps: list[float]
) -> AsyncIterator[Context]:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async with open_context(
        MANIFEST, config=config, secrets=secrets, transport=source.transport, sleep=sleep
    ) as ctx:
        yield ctx


def form(request: httpx.Request) -> dict[str, str]:
    """The fields of a form-encoded body."""
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


def google_error(status: int, reason: str, *, detail: str | None = None) -> dict[str, Any]:
    """A Google API error body, with the legacy ``errors`` list and the ``details`` list."""
    error: dict[str, Any] = {
        "code": status,
        "message": "Refused.",
        "errors": [{"reason": reason, "domain": "global", "message": "Refused."}],
    }
    if detail:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": detail}]
    return {"error": error}


def token_requests(source: MockSource) -> list[httpx.Request]:
    return [r for r in source.requests if r.url.host == "oauth2.googleapis.com"]


def bearer(request: httpx.Request) -> str:
    return request.headers["Authorization"].removeprefix("Bearer ")
