"""The context handed to every connector operation, and its HTTP helpers."""

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from .errors import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
)
from .items import Cursor
from .manifest import Manifest
from .version import SDK_VERSION

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
#: Retries after a network failure or a 5xx answer, for requests that are safe to repeat.
DEFAULT_RETRIES = 3
#: Longest wait a single request spends on rate limits before handing over to the engine.
DEFAULT_MAX_RATE_LIMIT_WAIT = 30.0

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_BACKOFF_CAP = 30.0
_RATE_LIMIT_FALLBACK = 60.0
_MAX_RATE_LIMIT_WAITS = 3

#: Returns where the next page is: a URL, query parameters to change, or None when done.
NextPage = Callable[[httpx.Response], str | Mapping[str, Any] | None]


def next_link(response: httpx.Response) -> str | None:
    """Next page according to the ``Link: <url>; rel="next"`` response header."""
    return response.links.get("next", {}).get("url")


@dataclass(frozen=True)
class FileText:
    """What the core read in a file: its text, or why there is none, in plain language."""

    state: Literal["done", "no_text", "unsupported", "too_large", "failed"]
    text: str = ""
    body_format: Literal["markdown", "text"] = "text"
    detail: str | None = None
    #: Only the beginning of the text was kept.
    truncated: bool = False


class FileReader(Protocol):
    """Reads the text of a document (PDF, Word, HTML...) within the limits of the core."""

    #: Larger files are not read: do not download them.
    max_bytes: int

    async def read(self, data: bytes, file_name: str) -> FileText:
        """Never raises for a bad file: the outcome says what happened."""
        ...


@dataclass
class Context[ConfigT: BaseModel, SecretsT: BaseModel]:
    """Everything an operation needs. Built by the engine, never by the connector."""

    #: Validated configuration (an instance of the manifest's ``config_model``).
    config: ConfigT
    #: Validated secrets. Read a value with ``.get_secret_value()`` and never log it.
    secrets: SecretsT
    #: Plain httpx client with timeouts set. Prefer ``request`` and ``paginate``.
    http: httpx.AsyncClient
    #: Logger of the connection. Secret values are masked in what it writes.
    logger: logging.LoggerAdapter
    #: Cursor of the last persisted checkpoint; empty on a first or full sync.
    cursor: Cursor = field(default_factory=dict)
    max_rate_limit_wait: float = DEFAULT_MAX_RATE_LIMIT_WAIT
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    #: Stable identifier assigned by the engine across checks, webhooks and syncs.
    connection_id: str | None = None
    #: Reads documents the connector downloads; None where the core cannot.
    files: FileReader | None = None
    #: Persist trust learned during setup before using credentials.
    persist_cursor: Callable[[], Awaitable[None]] | None = None

    async def request(
        self,
        method: str,
        url: str,
        *,
        allow: Collection[int] = (),
        retries: int | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """Send a request and return the response, or raise a ``ConnectorError``.

        - Network failures and 5xx answers are retried with exponential backoff, then raised
          as ``TransientError``. Only GET, HEAD and OPTIONS are retried unless ``retries`` says
          otherwise, because repeating a write could apply it twice.
        - A rate limit (429, or 403 with ``Retry-After`` or ``X-RateLimit-Remaining: 0``) is
          waited out when the wait is short, otherwise raised as ``RateLimitedError`` carrying
          ``retry_after``, so the engine resumes the sync later from the last checkpoint.
        - 401 raises ``AuthenticationError``, 403 ``PermissionLostError`` and any other status
          from 400 up ``ConnectorError``, unless listed in ``allow``: those responses are
          returned so the connector can explain them better.

        ``kwargs`` go to ``httpx.AsyncClient.request`` (``params``, ``headers``, ``json``...).
        """
        method = method.upper()
        if retries is None:
            retries = DEFAULT_RETRIES if method in _SAFE_METHODS else 0
        failures = 0
        waits = 0
        while True:
            try:
                response = await self.http.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                if failures >= retries:
                    raise TransientError(
                        "The source could not be reached.",
                        fix="Check that the address is right and the service is up.",
                    ) from exc
                await self.sleep(_backoff(failures))
                failures += 1
                continue

            status = response.status_code
            if status < 400:
                return response

            # Checked before ``allow``: a 403 the caller wants to explain may be a rate limit.
            delay = _rate_limit_delay(response)
            if delay is not None:
                if delay > self.max_rate_limit_wait or waits >= _MAX_RATE_LIMIT_WAITS:
                    raise RateLimitedError(retry_after=delay)
                self.logger.info("Rate limited, waiting %.0f seconds", delay)
                await self.sleep(delay)
                waits += 1
                continue

            if status in allow:
                return response

            if status >= 500 or status == 408:
                if failures >= retries:
                    raise TransientError(
                        f"The source answered with a temporary error ({status}).",
                        fix="Nothing to do: the sync is retried on its own.",
                    )
                await self.sleep(_backoff(failures))
                failures += 1
                continue

            raise _error_for(response)

    async def paginate(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        next_page: NextPage = next_link,
        **kwargs: Any,
    ) -> AsyncIterator[httpx.Response]:
        """Yield the response of every page of a GET listing.

        ``next_page`` reads a response and returns the URL of the next page, or the query
        parameters to change for it (page number, offset, cursor token), or ``None`` at the
        end. The default follows the ``Link`` header. Requests go through ``request``.
        """
        while True:
            response = await self.request("GET", url, params=params, **kwargs)
            yield response
            following = next_page(response)
            if following is None:
                return
            if isinstance(following, str):
                # A next URL already carries its query string.
                url, params = following, None
            else:
                params = {**(params or {}), **following}


@asynccontextmanager
async def open_context(
    manifest: Manifest,
    *,
    config: Mapping[str, Any] | BaseModel | None = None,
    secrets: Mapping[str, Any] | BaseModel | None = None,
    cursor: Cursor | None = None,
    persist_cursor: Callable[[], Awaitable[None]] | None = None,
    connection_id: str | None = None,
    files: FileReader | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    max_rate_limit_wait: float = DEFAULT_MAX_RATE_LIMIT_WAIT,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncIterator[Context[Any, Any]]:
    """Validate config and secrets against the manifest and build a context around a client.

    This is the entry point of the engine and of the test helpers. Invalid input raises
    ``InvalidConfigurationError`` naming the fields to correct.
    """
    valid_config = _validate(manifest.config_model, config, "configuration")
    valid_secrets = _validate(manifest.secrets_model, secrets, "secrets")
    logger = _RedactingLogger(
        logging.getLogger(f"syna.connectors.{manifest.key}"), _secret_values(valid_secrets)
    )
    async with httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": f"syna-connector-sdk/{SDK_VERSION} ({manifest.key})"},
        transport=transport,
    ) as http:
        yield Context(
            config=valid_config,
            secrets=valid_secrets,
            http=http,
            logger=logger,
            cursor=dict(cursor or {}),
            persist_cursor=persist_cursor,
            connection_id=connection_id,
            files=files,
            max_rate_limit_wait=max_rate_limit_wait,
            sleep=sleep,
        )


def _validate(
    model: type[BaseModel], data: Mapping[str, Any] | BaseModel | None, what: str
) -> BaseModel:
    try:
        return model.model_validate(data if data is not None else {})
    except ValidationError as exc:
        # Only locations and messages: the rejected input may be a secret.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or what}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise InvalidConfigurationError(
            f"The {what} of this connection is not valid ({problems}).",
            fix=f"Correct the {what} in the connection settings and save again.",
        ) from None


def _secret_values(secrets: BaseModel) -> tuple[str, ...]:
    values = (getattr(secrets, name) for name in type(secrets).model_fields)
    return tuple(
        value.get_secret_value()
        for value in values
        # Masking a very short value would garble unrelated text.
        if isinstance(value, SecretStr) and len(value.get_secret_value()) >= 4
    )


class _RedactingLogger(logging.LoggerAdapter):
    """Formats messages eagerly so secret values can be masked before any handler sees them."""

    def __init__(self, logger: logging.Logger, secrets: tuple[str, ...]) -> None:
        super().__init__(logger, None)
        self._secrets = secrets

    def log(self, level: int, msg: object, *args: Any, **kwargs: Any) -> None:
        if not self.isEnabledFor(level):
            return
        text = str(msg) % args if args else str(msg)
        for secret in self._secrets:
            text = text.replace(secret, "***")
        kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
        self.logger.log(level, text, **kwargs)


def _backoff(failures: int) -> float:
    base = min(_BACKOFF_CAP, 2.0**failures)
    return base * random.uniform(0.5, 1.0)


def _rate_limit_delay(response: httpx.Response) -> float | None:
    """Seconds to wait if the response is a rate limit, else None."""
    headers = response.headers
    retry_after = headers.get("retry-after")
    exhausted = headers.get("x-ratelimit-remaining") == "0"
    if response.status_code != 429 and not (
        response.status_code == 403 and (retry_after or exhausted)
    ):
        return None
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(retry_after).timestamp() - time.time())
            except (TypeError, ValueError):
                pass
    reset = _reset_delay(headers.get("x-ratelimit-reset"))
    return _RATE_LIMIT_FALLBACK if reset is None else reset + 1.0  # 1s absorbs clock skew


def _reset_delay(value: str | None) -> float | None:
    """Seconds until a reset header, given as epoch seconds (GitHub) or ISO 8601 (Jira)."""
    if not value:
        return None
    try:
        moment = float(value)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        moment = parsed.timestamp()
    return max(0.0, moment - time.time())


def _error_for(response: httpx.Response) -> ConnectorError:
    status = response.status_code
    if status == 401:
        return AuthenticationError(
            "The source rejected the credentials.",
            fix="Check that the token is still valid, then update the connection secrets.",
        )
    if status == 403:
        return PermissionLostError(
            "The credentials are not allowed to read or change this resource.",
            fix="Grant the missing permission in the source, then retry.",
        )
    request = response.request
    # The query string is left out: some sources carry credentials in it.
    return ConnectorError(
        f"The source answered {status} to {request.method} {request.url.copy_with(query=None)}."
    )
