"""The Jira Cloud connector."""

import base64
from typing import Any

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    CheckResult,
    Connector,
    Context,
    Manifest,
    PermissionLostError,
)

from .config import JiraConfig, JiraSecrets
from .version import __version__

API = "/rest/api/3"

type JiraContext = Context[JiraConfig, JiraSecrets]


class JiraConnector(Connector[JiraConfig, JiraSecrets]):
    manifest = Manifest(
        key="jira",
        name="Jira",
        description="Imports issues and their comments from Jira Cloud projects.",
        version=__version__,
        config_model=JiraConfig,
        secrets_model=JiraSecrets,
        capabilities=set(),
    )

    async def check(self, ctx: JiraContext) -> CheckResult:
        myself = await self._request(ctx, "GET", "/myself", allow=(404,))
        if myself.status_code == 404:
            return CheckResult.failure(
                f"There is no Jira site at {ctx.config.site_url}.",
                fix="Copy the address from your browser when Jira is open, up to atlassian.net.",
            )
        who = f"Connected as {myself.json().get('displayName') or 'the account'}."
        keys = ctx.config.projects
        if not keys:
            return CheckResult.success(f"{who} Choose the projects to import.")
        for key in keys:
            await self._project(ctx, key)
            granted = await self._request(
                ctx,
                "GET",
                "/mypermissions",
                params={"projectKey": key, "permissions": "BROWSE_PROJECTS"},
            )
            if not granted.json()["permissions"]["BROWSE_PROJECTS"]["havePermission"]:
                return CheckResult.failure(
                    f"The account can see the project {key} but cannot browse its issues.",
                    fix="Give the account the Browse projects permission on it in Jira.",
                )
        count = "1 project" if len(keys) == 1 else f"{len(keys)} projects"
        return CheckResult.success(f"{who} {count} can be read.")

    async def _project(self, ctx: JiraContext, key: str) -> dict[str, Any]:
        """The project object. A missing project and a hidden one look the same in Jira."""
        response = await self._request(ctx, "GET", f"/project/{key}", allow=(404,))
        if response.status_code == 404:
            raise _unreadable(key)
        return response.json()

    async def _request(
        self, ctx: JiraContext, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        try:
            return await ctx.request(
                method, f"{ctx.config.site_url}{API}{path}", headers=_headers(ctx), **kwargs
            )
        except AuthenticationError:
            raise AuthenticationError(
                "Jira rejected the email and API token: one of them is wrong, or the token "
                "expired or was revoked.",
                fix=(
                    "Create a new API token (without scopes) for the same account at "
                    "id.atlassian.com and save it with the account email in the connection."
                ),
            ) from None


def _headers(ctx: JiraContext) -> dict[str, str]:
    pair = f"{ctx.secrets.email.get_secret_value()}:{ctx.secrets.api_token.get_secret_value()}"
    return {
        "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
        "Accept": "application/json",
    }


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the project {key}.",
        fix=(
            "Check that the project still exists with this key and that the account has the "
            "Browse projects permission on it, or remove it from the connection."
        ),
    )
