"""Requests to a Google REST API with the access token of the connection.

Google explains a refusal in the JSON body rather than in the status alone: the same 403
means "API not enabled", "scope missing", "rate limit" or "no access to this file". The
client reads the reason and raises the SDK error that tells the admin what to do.
"""

import time
from collections.abc import Callable, Collection, Sequence
from typing import Any

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
)

from .auth import GoogleAuth, delegation_fix, service_account

#: Reasons Google gives, with a 403, for a request refused because of a quota.
RATE_LIMIT_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "quotaExceeded"}
)
_DISABLED_REASONS = frozenset({"SERVICE_DISABLED", "accessNotConfigured"})
_SCOPE_REASONS = frozenset(
    {"ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientPermissions", "insufficientScopes"}
)
#: Short waits for a quota refusal before handing over to the engine.
_THROTTLE_WAITS = (1.0, 2.0, 4.0)
_THROTTLE_RETRY_AFTER = 60.0


def error_reasons(response: httpx.Response) -> set[str]:
    """Machine-readable reasons of a Google error response (both formats Google uses)."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return set()
    if not isinstance(error, dict):
        return set()
    reasons = {str(entry.get("reason")) for entry in error.get("errors") or [] if entry}
    reasons |= {str(entry.get("reason")) for entry in error.get("details") or [] if entry}
    reasons.discard("None")
    return reasons


class GoogleClient:
    """Calls one Google API on behalf of a connection.

    ``api`` is the name of the API as the Google Cloud console lists it (for example
    "Google Drive API"): messages telling the admin to enable it use that name.
    """

    def __init__(
        self,
        api: str,
        scopes: Sequence[str],
        *,
        requires_user: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.api = api
        self.auth = GoogleAuth(scopes, requires_user=requires_user, clock=clock)

    @property
    def scopes(self) -> tuple[str, ...]:
        return self.auth.scopes

    async def request(
        self,
        ctx: Any,
        method: str,
        url: str,
        *,
        allow: Collection[int] = (),
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """Like ``ctx.request``, signed in, and with Google's refusals explained.

        A refused access token is renewed once. A quota refusal is retried after a short
        wait, then raised as ``RateLimitedError``. A 403 listed in ``allow`` is returned when
        it is not about quotas, so the caller can read ``error_reasons`` itself.
        """
        allowed = {*allow, 401, 403}
        renewed = False
        throttled = 0
        while True:
            token = await self.auth.token(ctx)
            response = await ctx.request(
                method,
                url,
                headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                allow=allowed,
                **kwargs,
            )
            status = response.status_code
            if status == 401:
                if not renewed:
                    # Revoked or expired earlier than announced: one fresh token, then give up.
                    self.auth.forget(ctx)
                    renewed = True
                    continue
                if 401 in allow:
                    return response
                raise AuthenticationError(
                    f"Google refused the access of this connection to the {self.api}.",
                    fix=self._reauthorize(ctx),
                )
            if status == 403:
                reasons = error_reasons(response)
                if reasons & RATE_LIMIT_REASONS:
                    # A refused request was not applied, so repeating a write is safe here.
                    if throttled < len(_THROTTLE_WAITS):
                        ctx.logger.info("Google quota reached, waiting before retrying")
                        await ctx.sleep(_THROTTLE_WAITS[throttled])
                        throttled += 1
                        continue
                    raise RateLimitedError(retry_after=_THROTTLE_RETRY_AFTER)
                if 403 in allow:
                    return response
                raise self.refusal(ctx, reasons)
            return response

    def refusal(self, ctx: Any, reasons: set[str]) -> ConnectorError:
        """The error matching a 403 that is not a quota refusal."""
        if reasons & _DISABLED_REASONS:
            return InvalidConfigurationError(
                f"The {self.api} is not enabled in the Google Cloud project of these credentials.",
                fix=(
                    "In the Google Cloud console, select the project that holds the service "
                    "account or the OAuth client, open APIs & Services, Library, search for "
                    f"{self.api} and choose Enable. Wait a few minutes, then retry."
                ),
            )
        if reasons & _SCOPE_REASONS:
            return AuthenticationError(
                "The Google authorization of this connection does not include the access "
                "Syna needs.",
                fix=self._reauthorize(ctx),
            )
        if "domainPolicy" in reasons:
            return PermissionLostError(
                f"Your Google Workspace administrator does not allow apps to use the {self.api}.",
                fix=(
                    "Ask the administrator to allow access for this app in the Google Admin "
                    "console, under Security, Access and data control, API controls."
                ),
            )
        return PermissionLostError(
            "Google does not allow these credentials to read or change this resource.",
            fix="Check that the account can open it in Google, then retry.",
        )

    def _reauthorize(self, ctx: Any) -> str:
        if ctx.config.auth == "service_account":
            if ctx.config.impersonate:
                try:
                    account = service_account(ctx.secrets)
                except ConnectorError:
                    account = None
                return delegation_fix(account, self.scopes)
            return "Check that the service account key saved in the connection is still valid."
        return (
            "Authorize Syna again with the same Google account, accept every permission it "
            f"asks for ({', '.join(self.scopes)}), and save the new refresh token."
        )
