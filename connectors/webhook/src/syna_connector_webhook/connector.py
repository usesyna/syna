"""The generic webhook connector: one authenticated JSON request becomes one item."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from syna_connector_sdk import (
    Capability,
    CheckResult,
    Connector,
    Context,
    Item,
    ItemType,
    ItemUpsert,
    Manifest,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
    secrets_equal,
    verify_hmac_sha256,
)

from .config import FieldMapping, WebhookConfig, WebhookSecrets
from .version import __version__

TITLE_LENGTH = 120

type WebhookContext = Context[WebhookConfig, WebhookSecrets]


class WebhookConnector(Connector[WebhookConfig, WebhookSecrets]):
    manifest = Manifest(
        key="webhook",
        name="Webhook",
        description="Receives JSON events pushed by any system and keeps each one as an item.",
        version=__version__,
        config_model=WebhookConfig,
        secrets_model=WebhookSecrets,
        capabilities={Capability.WEBHOOK},
    )

    async def check(self, ctx: WebhookContext) -> CheckResult:
        # Nothing to call: the connection is ready as soon as its settings are valid.
        if ctx.config.authentication == "bearer":
            how = "Send the secret in the Authorization header, as 'Bearer <secret>'."
        else:
            how = (
                "Sign the body of each request with HMAC-SHA256 using the secret and send "
                f"the hexadecimal result in the {ctx.config.signature_header} header."
            )
        return CheckResult.success(f"Ready to receive JSON requests. {how}")

    async def handle_webhook(self, ctx: WebhookContext, request: WebhookRequest) -> WebhookResult:
        config = ctx.config
        if len(request.body) > config.max_payload_bytes:
            raise WebhookRejectedError(
                f"The request is larger than the limit of {config.max_payload_bytes} bytes.",
                fix="Send less data per request or raise the size limit of the connection.",
                status_code=413,
            )
        if not _authentic(ctx, request):
            raise WebhookRejectedError(
                "The request is not signed with the secret of this connection.",
                fix="Check that the sending system uses the same secret and authentication.",
            )
        payload = request.json()
        if not isinstance(payload, dict):
            raise _unusable("The payload must be a JSON object.")
        item = build_item(config.mapping, payload, hashlib.sha256(request.body).hexdigest())
        return WebhookResult(
            events=[ItemUpsert(item)], delivery_id=request.header(config.delivery_header)
        )


def _authentic(ctx: WebhookContext, request: WebhookRequest) -> bool:
    secret = ctx.secrets.secret.get_secret_value()
    if ctx.config.authentication == "bearer":
        scheme, _, token = (request.header("Authorization") or "").partition(" ")
        return scheme.lower() == "bearer" and secrets_equal(secret, token.strip())
    signature = (request.header(ctx.config.signature_header) or "").strip()
    return verify_hmac_sha256(secret, request.body, signature.removeprefix("sha256="))


def build_item(mapping: FieldMapping, payload: dict[str, Any], digest: str) -> Item:
    """Map a payload to an item. ``digest`` identifies payloads that carry no identifier."""
    title = _text(_lookup(payload, mapping.title))
    body = _text(_lookup(payload, mapping.body))
    if not title and not body:
        raise _unusable(
            f"The payload has neither a title nor a body "
            f"(looked for '{mapping.title}' and '{mapping.body}')."
        )
    if not title:
        first_line = body.splitlines()[0]
        title = first_line[:TITLE_LENGTH]

    external_id = _lookup(payload, mapping.external_id)
    if isinstance(external_id, bool) or not isinstance(external_id, str | int) or external_id == "":
        # The same payload sent twice is the same item.
        external_id = f"sha256:{digest}"

    url = _lookup(payload, mapping.url)
    if not (isinstance(url, str) and url.startswith(("https://", "http://"))):
        url = None

    occurred_at = _moment(_lookup(payload, mapping.occurred_at), mapping.occurred_at)
    metadata = _lookup(payload, mapping.metadata)
    return Item(
        external_id=str(external_id),
        type=ItemType.DOCUMENT,
        title=title,
        body=body,
        url=url,
        created_at=occurred_at,
        updated_at=occurred_at,
        metadata=metadata if isinstance(metadata, dict) else {},
    )


def _lookup(payload: Any, path: str) -> Any:
    """Value at a dotted path, or None when any step is missing."""
    value = payload
    for step in path.split("."):
        if isinstance(value, dict):
            value = value.get(step)
        elif isinstance(value, list) and step.isdigit() and int(step) < len(value):
            value = value[int(step)]
        else:
            return None
    return value


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, indent=2, ensure_ascii=False)


def _moment(value: Any, path: str) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, int | float):
            return datetime.fromtimestamp(value, UTC)
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError, OSError):
        raise _unusable(
            f"The value of '{path}' is not a date: use ISO 8601, like 2026-03-01T09:30:00Z."
        ) from None
    # A date without offset is read as UTC.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _unusable(message: str) -> WebhookRejectedError:
    return WebhookRejectedError(
        message,
        fix="Change what the sending system sends, or the field mapping of the connection.",
        status_code=422,
    )
