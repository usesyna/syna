"""The Jira Cloud connector."""

import base64
from typing import Any

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    Capability,
    CheckResult,
    Connector,
    Context,
    Estimate,
    Manifest,
    PermissionLostError,
    Resource,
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
        capabilities={Capability.DISCOVERY},
        discovery_field="projects",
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

    async def discover(self, ctx: JiraContext) -> list[Resource]:
        pages = ctx.paginate(
            _url(ctx, "/project/search"),
            params={
                "action": "browse",
                "orderBy": "key",
                "expand": "description",
                "maxResults": 50,
            },
            headers=_headers(ctx),
            next_page=_next_offset,
            allow=(404,),
        )
        site = ctx.config.site_url
        return [
            Resource(
                id=project["key"],
                name=f"{project['name']} ({project['key']})",
                description=project.get("description") or None,
                url=f"{site}/browse/{project['key']}",
            )
            async for response in pages
            # Jira answers 404 when the account cannot browse any project.
            if response.status_code == 200
            for project in response.json()["values"]
        ]

    async def estimate(self, ctx: JiraContext) -> Estimate:
        total = 0
        for key in ctx.config.projects:
            counted = await self._request(
                ctx,
                "POST",
                "/search/approximate-count",
                json={"jql": _scope(ctx.config, key)},
                allow=(400,),
            )
            # An unknown or hidden project makes the query invalid.
            if counted.status_code == 400:
                raise _unreadable(key)
            total += counted.json()["count"]
        note = "Comments are not counted." if ctx.config.comments else None
        return Estimate(items=total, note=note)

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
            return await ctx.request(method, _url(ctx, path), headers=_headers(ctx), **kwargs)
        except AuthenticationError:
            raise AuthenticationError(
                "Jira rejected the email and API token: one of them is wrong, or the token "
                "expired or was revoked.",
                fix=(
                    "Create a new API token (without scopes) for the same account at "
                    "id.atlassian.com and save it with the account email in the connection."
                ),
            ) from None


def _url(ctx: JiraContext, path: str) -> str:
    return f"{ctx.config.site_url}{API}{path}"


def _headers(ctx: JiraContext) -> dict[str, str]:
    pair = f"{ctx.secrets.email.get_secret_value()}:{ctx.secrets.api_token.get_secret_value()}"
    return {
        "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
        "Accept": "application/json",
    }


def _scope(config: JiraConfig, project: str) -> str:
    """JQL of the issues of a project within the import scope."""
    jql = f'project = "{project}"'
    if config.start_date:
        jql += f' AND updated >= "{config.start_date.isoformat()}"'
    return jql


def _next_offset(response: httpx.Response) -> dict[str, int] | None:
    """Next page of a Jira listing paginated by offset (``startAt``)."""
    if response.status_code != 200:
        return None
    page = response.json()
    if page.get("isLast", True) or not page["values"]:
        return None
    return {"startAt": page["startAt"] + len(page["values"])}


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the project {key}.",
        fix=(
            "Check that the project still exists with this key and that the account has the "
            "Browse projects permission on it, or remove it from the connection."
        ),
    )
