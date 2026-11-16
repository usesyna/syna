"""The Jira Cloud connector."""

import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    Context,
    Estimate,
    Event,
    ItemDelete,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    Resource,
)

from .config import JiraConfig, JiraSecrets
from .mapping import (
    ISSUE_FIELDS,
    comment_external_id,
    comment_item,
    is_restricted,
    issue_external_id,
    issue_item,
    sprint_field,
)
from .version import __version__

API = "/rest/api/3"
PAGE_SIZE = 100

type JiraContext = Context[JiraConfig, JiraSecrets]


class JiraConnector(Connector[JiraConfig, JiraSecrets]):
    manifest = Manifest(
        key="jira",
        name="Jira",
        description="Imports issues and their comments from Jira Cloud projects.",
        version=__version__,
        config_model=JiraConfig,
        secrets_model=JiraSecrets,
        capabilities={Capability.PULL, Capability.DISCOVERY},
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

    async def pull(self, ctx: JiraContext) -> AsyncIterator[Event]:
        cursor: dict[str, Any] = {"projects": dict(ctx.cursor.get("projects", {}))}
        if not ctx.config.projects:
            return
        site = await self._site(ctx)
        unreadable: list[PermissionLostError] = []
        for key in ctx.config.projects:
            try:
                async for event in self._pull_project(ctx, site, key, cursor):
                    yield event
            except PermissionLostError as error:
                # The other projects are still synchronized; the error is raised last.
                unreadable.append(error)
        if unreadable:
            raise unreadable[0]

    async def _pull_project(
        self, ctx: JiraContext, site: "_Site", key: str, cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        project = await self._project(ctx, key)
        state = dict(cursor["projects"].get(key, {}))
        cursor["projects"][key] = state
        fields = site.fields(comments=ctx.config.comments)
        since = _parse(state["issues"]) if "issues" in state else None
        # Issues already emitted whose update falls in the minute the search restarts from.
        seen: set[str] = set()
        token: str | None = None
        while True:
            # The project id keeps working after the project key is changed.
            jql = " AND ".join(
                clause
                for clause in (f"project = {project['id']}", _since(ctx.config, since, site.zone))
                if clause
            )
            params: dict[str, Any] = {
                "jql": f"{jql} ORDER BY updated ASC, key ASC",
                "fields": ",".join(fields),
                "maxResults": PAGE_SIZE,
            }
            if token:
                params["nextPageToken"] = token
            response = await self._request(ctx, "GET", "/search/jql", params=params, allow=(400,))
            if response.status_code == 400:
                raise _unreadable(key)
            page = response.json()
            issues = page.get("issues") or []
            for issue in issues:
                if issue["id"] not in seen:
                    async for event in self._issue_events(ctx, site, issue):
                        yield event
            if issues:
                last = _parse(issues[-1]["fields"]["updated"])
                if since is None or _minute(last) != _minute(since):
                    # JQL compares updates by the minute. Searching again from the newest
                    # minute, rather than following the page token, does not skip issues
                    # that move to the end of the results when updated during the sync.
                    since, token, seen = last, None, set()
                else:
                    # A full page updated within the same minute: keep paging.
                    token = page.get("nextPageToken")
                seen.update(
                    issue["id"]
                    for issue in issues
                    if _minute(_parse(issue["fields"]["updated"])) == _minute(since)
                )
                state["issues"] = _format(since)
            yield Checkpoint(cursor)
            if page.get("isLast") or not page.get("nextPageToken"):
                return

    async def _issue_events(
        self, ctx: JiraContext, site: "_Site", issue: dict[str, Any]
    ) -> AsyncIterator[Event]:
        if is_restricted(issue):
            # Its comments go with it.
            yield ItemDelete(issue_external_id(issue["id"]))
            return
        yield ItemUpsert(issue_item(ctx.config.site_url, issue, site.sprint_field))
        if not ctx.config.comments:
            return
        for comment in await self._comments(ctx, issue):
            if is_restricted(comment):
                yield ItemDelete(comment_external_id(issue["id"], comment["id"]))
            else:
                yield ItemUpsert(
                    comment_item(ctx.config.site_url, issue["id"], issue["key"], comment)
                )

    async def _comments(self, ctx: JiraContext, issue: dict[str, Any]) -> list[dict[str, Any]]:
        """Every comment of an issue: the search returns the first ones only."""
        listed = issue["fields"].get("comment") or {}
        comments = listed.get("comments") or []
        if listed.get("total", 0) <= len(comments):
            return comments
        pages = ctx.paginate(
            _url(ctx, f"/issue/{issue['id']}/comment"),
            params={"orderBy": "created", "maxResults": PAGE_SIZE},
            headers=_headers(ctx),
            next_page=_next_offset,
            allow=(404,),
        )
        # A 404 means the issue was deleted in the meantime.
        return [
            comment
            async for response in pages
            if response.status_code == 200
            for comment in response.json()["comments"]
        ]

    async def _site(self, ctx: JiraContext) -> "_Site":
        """What the sync needs to know about the site and the account."""
        zone_name = (await self._request(ctx, "GET", "/myself")).json().get("timeZone")
        try:
            zone: tzinfo = ZoneInfo(zone_name) if zone_name else UTC
        except (ZoneInfoNotFoundError, ValueError):
            zone = UTC
        fields = (await self._request(ctx, "GET", "/field")).json()
        return _Site(zone=zone, sprint_field=sprint_field(fields))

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


@dataclass(frozen=True)
class _Site:
    #: Time zone of the account, in which JQL reads dates.
    zone: tzinfo
    sprint_field: str | None

    def fields(self, *, comments: bool) -> list[str]:
        fields = list(ISSUE_FIELDS)
        if self.sprint_field:
            fields.append(self.sprint_field)
        if comments:
            fields.append("comment")
        return fields


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _format(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _since(config: JiraConfig, since: datetime | None, zone: tzinfo) -> str:
    """JQL bound of the issues to read, written in the time zone of the account."""
    if since is not None:
        return f'updated >= "{since.astimezone(zone).strftime("%Y-%m-%d %H:%M")}"'
    if config.start_date:
        return f'updated >= "{config.start_date.isoformat()}"'
    return ""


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
    """Next page of a Jira listing paginated by offset (``startAt``).

    Project listings say ``isLast``; comment listings give a ``total`` instead.
    """
    if response.status_code != 200:
        return None
    page = response.json()
    values = page.get("values", page.get("comments")) or []
    following = page["startAt"] + len(values)
    if not values or page.get("isLast") or following >= page.get("total", following + 1):
        return None
    return {"startAt": following}


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the project {key}.",
        fix=(
            "Check that the project still exists with this key and that the account has the "
            "Browse projects permission on it, or remove it from the connection."
        ),
    )
