"""Incoming webhooks: the request a connector receives and what it answers."""

import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .errors import WebhookRejectedError
from .items import ItemEvent


@dataclass(frozen=True)
class WebhookRequest:
    """The raw HTTP request, exactly as received. Nothing in it is trusted yet.

    ``received`` is set by the engine: see :meth:`already_received`.
    """

    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, str] = field(default_factory=dict)
    received: Callable[[str | None, str | None], Awaitable[bool]] | None = field(
        default=None, compare=False, repr=False
    )

    def __post_init__(self) -> None:
        lowered = {name.lower(): value for name, value in self.headers.items()}
        object.__setattr__(self, "headers", lowered)

    def header(self, name: str) -> str | None:
        """Value of a header, whatever its case."""
        return self.headers.get(name.lower())

    async def already_received(
        self, delivery_id: str | None = None, replay_key: str | None = None
    ) -> bool:
        """Whether the connection already received a delivery with this identifier or
        replay key (see :class:`WebhookResult`). Ask it once the request is authenticated,
        before work a replay does not need, such as requests to the source: the engine
        drops the replay in any case. False when nothing tells."""
        if self.received is None:
            return False
        return await self.received(delivery_id, replay_key)

    def json(self) -> Any:
        """Parse the body as JSON. Call it only after the request is authenticated."""
        try:
            return json.loads(self.body)
        except ValueError as exc:
            raise WebhookRejectedError(
                "The request body is not valid JSON.",
                fix="Send a JSON body encoded as UTF-8.",
                status_code=400,
            ) from exc


@dataclass(frozen=True)
class WebhookResponse:
    """What the engine answers the sender instead of its usual acknowledgement.

    For sources that expect a specific answer, such as the challenge of an
    endpoint verification. Return it only after authenticating the request.
    """

    status_code: int = 200
    body: bytes | str = b""
    content_type: str = "text/plain"


@dataclass(frozen=True)
class WebhookResult:
    """Outcome of an authenticated request.

    ``delivery_id`` identifies the delivery in the source. The engine remembers the identifiers
    it has processed for the connection and drops a request that reuses one, so a replayed
    request has no effect. Return it whenever the source or the payload provides one.

    ``response``, when set, is sent back to the source as it is; by default the
    engine acknowledges the request itself.

    ``replay_key`` identifies what the source signed, such as a hash of the body, when the
    signature does not cover the delivery identifier: a request that reuses either is
    dropped, so a signed body sent again under another identifier has no effect either.
    It comes last, so results built by position keep their meaning.
    """

    events: tuple[ItemEvent, ...] = ()
    delivery_id: str | None = None
    response: WebhookResponse | None = None
    replay_key: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "events", tuple(self.events))


def hmac_sha256(secret: str, message: bytes) -> str:
    """Hex HMAC-SHA256 of ``message`` keyed with ``secret``."""
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_hmac_sha256(secret: str, message: bytes, signature: str | None) -> bool:
    """Check a hex HMAC-SHA256 signature in constant time. A missing signature is invalid."""
    if not secret or not signature:
        return False
    return hmac.compare_digest(hmac_sha256(secret, message), signature.strip().lower())


def secrets_equal(expected: str, received: str | None) -> bool:
    """Compare a shared secret with a received value in constant time."""
    if not expected or not received:
        return False
    return hmac.compare_digest(expected.encode(), received.encode())
