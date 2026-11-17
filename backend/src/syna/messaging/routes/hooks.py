"""Incoming webhooks: their management by channel managers and the public address."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, declares, responses
from syna.limits import INCOMING_WEBHOOK_MAX_BYTES
from syna.messaging import hooks
from syna.messaging.access import ConversationDep
from syna.messaging.integration_models import IncomingWebhook
from syna.messaging.integration_schemas import (
    IncomingWebhookCreate,
    IncomingWebhookCreated,
    IncomingWebhookDeliveryOut,
    IncomingWebhookOut,
    IncomingWebhookPosted,
    IncomingWebhookUpdate,
)

router = APIRouter()


@declares(403, 404)
async def managed_webhook(
    webhook_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> IncomingWebhook:
    """Dependency for the routes of one webhook: managers of its channel."""
    return await hooks.require_webhook(session, principal, webhook_id)


ManagedWebhook = Annotated[IncomingWebhook, Depends(managed_webhook)]


@router.get("/conversations/{conversation_id}/webhooks", responses=responses(403, 409))
async def list_channel_webhooks(
    access: ConversationDep, session: SessionDep
) -> list[IncomingWebhookOut]:
    """The incoming webhooks of a channel (its managers, and admins who read it)."""
    return await hooks.list_webhooks(session, access)


@router.post(
    "/conversations/{conversation_id}/webhooks",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409),
)
async def create_channel_webhook(
    payload: IncomingWebhookCreate,
    access: ConversationDep,
    principal: PrincipalDep,
    session: SessionDep,
) -> IncomingWebhookCreated:
    """Create an address where an external system posts in the channel. The secret is shown
    once. Posts appear as the webhook (`author_kind` `integration`), never as a person. It
    takes a browser session (403 `auth.session_required` for a token)."""
    created = await hooks.create_webhook(session, principal, access, payload)
    await session.commit()
    return created


@router.patch("/webhooks/{webhook_id}")
async def update_channel_webhook(
    payload: IncomingWebhookUpdate,
    webhook: ManagedWebhook,
    principal: PrincipalDep,
    session: SessionDep,
) -> IncomingWebhookOut:
    """Rename it, change how its posts look, or pause it. Resuming a paused one takes a
    browser session (403 `auth.session_required` for a token)."""
    await hooks.update_webhook(session, principal, webhook, payload)
    await session.commit()
    return hooks.webhook_out(webhook)


@router.post("/webhooks/{webhook_id}/secret")
async def rotate_channel_webhook_secret(
    webhook: ManagedWebhook, principal: PrincipalDep, session: SessionDep
) -> IncomingWebhookCreated:
    """A new secret, shown once: the previous one stops working at once. It takes a browser
    session (403 `auth.session_required` for a token)."""
    rotated = await hooks.rotate_secret(session, principal, webhook)
    await session.commit()
    return rotated


@router.delete("/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_channel_webhook(webhook: ManagedWebhook, session: SessionDep) -> None:
    """Revoke the webhook: its address answers 404 from now on."""
    await hooks.revoke(session, webhook)
    await session.commit()


@router.get("/webhooks/{webhook_id}/deliveries")
async def list_channel_webhook_deliveries(
    webhook: ManagedWebhook, session: SessionDep
) -> list[IncomingWebhookDeliveryOut]:
    """The last requests the webhook received, newest first: time, outcome and size."""
    return await hooks.list_deliveries(session, webhook)


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if (
        declared
        and declared.isascii()
        and declared.isdigit()
        and int(declared) > INCOMING_WEBHOOK_MAX_BYTES
    ):
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > INCOMING_WEBHOOK_MAX_BYTES:
            raise _too_large()
    return bytes(body)


def _too_large() -> ApiError:
    return ApiError(
        status.HTTP_413_CONTENT_TOO_LARGE,
        "webhook.too_large",
        "The request is too large",
        params={"max_bytes": INCOMING_WEBHOOK_MAX_BYTES},
    )


@router.post("/hooks/channels/{hook_id}", responses=responses(404, 409, 413, 422, 429))
async def post_to_channel_webhook(
    hook_id: str, request: Request, session: SessionDep
) -> IncomingWebhookPosted:
    """Public: post a message in the channel of a webhook.

    Body: `{"text": "<Markdown>", "title": "...", "thread_key": "..."}`. With the
    `signature` authentication, send `X-Syna-Timestamp` (Unix seconds, within 300
    seconds) and `X-Syna-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>." + body>`;
    with `header`, `Authorization: Bearer <secret>`. An unknown address and a failed
    authentication both answer 404. Posts with the same `thread_key` share a thread.
    """
    body = await _read_body(request)
    try:
        message = await hooks.receive(session, hook_id, body, dict(request.headers))
    except hooks.Refused as refused:
        await session.commit()
        raise refused.error from None
    await session.commit()
    return IncomingWebhookPosted(message_id=message.id)
