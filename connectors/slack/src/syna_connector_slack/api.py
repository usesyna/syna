"""Calls to the Slack Web API and the translation of its errors.

Slack answers almost every failure with HTTP 200 and ``{"ok": false, "error": "<code>"}``,
which ``ctx.request`` cannot see, so every call goes through ``call``.
"""

from collections.abc import AsyncIterator, Collection
from typing import Any

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    Context,
    PermissionLostError,
    RateLimitedError,
    TransientError,
)

from .config import SlackConfig, SlackSecrets

API = "https://slack.com/api"
PAGE_SIZE = 200
#: The limits of Slack are per minute: a sync waits this long, this many times for a request.
LONGEST_WAIT = 60.0
WAITS = 3

type SlackContext = Context[SlackConfig, SlackSecrets]

_AUTH_ERRORS = {
    "invalid_auth",
    "not_authed",
    "token_revoked",
    "token_expired",
    "account_inactive",
    "invalid_token",
}
_TEMPORARY_ERRORS = {"fatal_error", "internal_error", "service_unavailable", "request_timeout"}
_DENIED_ERRORS = {"access_denied", "no_permission", "restricted_action", "not_allowed_token_type"}

INVITE_FIX = (
    "In Slack, open the channel and add the app to it (type /invite and choose the app), "
    "then try again."
)


def missing_scopes_error(scopes: Collection[str]) -> PermissionLostError:
    names = ", ".join(sorted(scopes))
    plural = len(scopes) != 1
    return PermissionLostError(
        f"The Slack app is missing the permission{'s' if plural else ''} {names}.",
        fix=(
            f"In your Slack app open OAuth & Permissions, add {'them' if plural else 'it'} under "
            "Bot Token Scopes, choose Reinstall to Workspace, then save the new Bot User OAuth "
            "Token in the connection."
        ),
    )


def _raise(code: str, data: dict[str, Any], response: httpx.Response, label: str) -> None:
    if code in _AUTH_ERRORS:
        raise AuthenticationError(
            "Slack rejected the bot token: it is wrong, revoked or the app was removed.",
            fix=(
                "Copy the Bot User OAuth Token (it starts with xoxb-) from OAuth & Permissions "
                "in your Slack app and save it in the connection."
            ),
        )
    if code == "missing_scope":
        needed = [scope for scope in str(data.get("needed", "")).split(",") if scope]
        raise missing_scopes_error(needed or ["(see OAuth & Permissions)"])
    if code == "channel_not_found":
        raise PermissionLostError(
            f"The bot cannot see the channel {label}.",
            fix=(
                "Check that the channel still exists. The bot only sees private channels it "
                "belongs to: add the app to the channel in Slack."
            ),
        )
    if code == "not_in_channel":
        raise PermissionLostError(f"The bot is not a member of {label}.", fix=INVITE_FIX)
    if code == "is_archived":
        raise ConnectorError(f"{label} is archived, so nothing can be posted there.")
    if code == "ratelimited":
        retry = response.headers.get("retry-after", "")
        raise RateLimitedError(retry_after=float(retry) if retry.isdigit() else None)
    if code in _TEMPORARY_ERRORS:
        raise TransientError(
            f"Slack reported a temporary problem ({code}).",
            fix="Nothing to do: the sync is retried on its own.",
        )
    if code in _DENIED_ERRORS:
        raise PermissionLostError(
            "Slack did not allow this request.",
            fix="Check the permissions of the app and the settings of the workspace.",
        )
    raise ConnectorError(f"Slack answered with the error '{code}'.")


async def send(
    ctx: SlackContext,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    body: dict[str, Any] | None = None,
    channel: str = "the channel",
    allow: Collection[str] = (),
) -> tuple[dict[str, Any], httpx.Headers]:
    """Call a Web API method. Returns the answer and its headers.

    A Slack error code listed in ``allow`` is returned in the answer instead of raised.
    ``channel`` names the channel in the messages about channels.
    """
    response = await ctx.request(
        "POST" if body is not None else "GET",
        f"{API}/{method}",
        params=params,
        json=body,
        headers={"Authorization": f"Bearer {ctx.secrets.bot_token.get_secret_value()}"},
    )
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise TransientError(
            "Slack sent an answer that could not be read.",
            fix="Nothing to do: the sync is retried on its own.",
        )
    if not data.get("ok"):
        code = str(data.get("error", "unknown_error"))
        if code not in allow:
            _raise(code, data, response, channel)
    return data, response.headers


async def call(
    ctx: SlackContext,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    body: dict[str, Any] | None = None,
    channel: str = "the channel",
    allow: Collection[str] = (),
) -> dict[str, Any]:
    return (await send(ctx, method, params, body=body, channel=channel, allow=allow))[0]


async def pages(
    ctx: SlackContext,
    method: str,
    params: dict[str, Any],
    *,
    channel: str = "the channel",
    allow: Collection[str] = (),
    patient: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """Every page of a listing that paginates with ``response_metadata.next_cursor``.

    A sync is ``patient``: it waits out the limits per minute, which would otherwise make it
    read the first pages again at every attempt.
    """
    params = dict(params)
    waits = 0
    while True:
        try:
            data = await call(ctx, method, params, channel=channel, allow=allow)
        except RateLimitedError as refused:
            delay = LONGEST_WAIT if refused.retry_after is None else refused.retry_after
            if not patient or delay > LONGEST_WAIT or waits >= WAITS:
                raise
            ctx.logger.info("Slack asked to slow down, waiting %.0f seconds", delay)
            await ctx.sleep(delay)
            waits += 1
            continue
        waits = 0
        yield data
        following = (data.get("response_metadata") or {}).get("next_cursor")
        if not data.get("ok") or not following:
            return
        params["cursor"] = following
