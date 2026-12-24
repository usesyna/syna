"""The YouTrack connector."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from syna_connector_sdk import (
    AuthenticationError,
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Estimate,
    Event,
    InvalidConfigurationError,
    ItemDelete,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    Resource,
    TransientError,
    action,
)

from .actions import (
    AddCommentInput,
    AddedComment,
    CreatedIssue,
    CreateIssueInput,
    commented,
)
from .config import YouTrackConfig, YouTrackSecrets
from .mapping import (
    COMMENT_FIELDS,
    ISSUE_FIELDS,
    comment_external_id,
    comment_item,
    is_restricted,
    issue_external_id,
    issue_item,
    moment,
)
from .version import __version__

PAGE_SIZE = 100
#: A sync starts this far before the newest update it has seen: search times have a limited
#: precision, and a local time is ambiguous when clocks go back. Reading twice is harmless.
OVERLAP = timedelta(hours=1)
#: Added when the time zone of the account is unknown, to cover any of them.
UNKNOWN_ZONE_LOOKBACK = timedelta(days=1)
#: How many times a count YouTrack has not finished is asked again.
COUNT_ATTEMPTS = 5

type YouTrackContext = Context[YouTrackConfig, YouTrackSecrets]


class YouTrackConnector(Connector[YouTrackConfig, YouTrackSecrets]):
    manifest = Manifest(
        key="youtrack",
        name="YouTrack",
        description="Imports issues and their comments from YouTrack projects.",
        version=__version__,
        config_model=YouTrackConfig,
        secrets_model=YouTrackSecrets,
        capabilities={Capability.PULL, Capability.ACTIONS, Capability.DISCOVERY},
        discovery_field="projects",
    )

    async def check(self, ctx: YouTrackContext) -> CheckResult:
        me = await self._me(ctx)
        if me.get("guest"):
            return CheckResult.failure(
                "YouTrack treats the connection as a guest, so the token is not being used.",
                fix="Create a new permanent token with the YouTrack scope and save it.",
            )
        who = f"Connected as {me.get('fullName') or me.get('login') or 'the account'}."
        keys = ctx.config.projects
        if not keys:
            return CheckResult.success(f"{who} Choose the projects to import.")
        projects = await self._projects(ctx)
        for key in keys:
            if key not in projects:
                raise _unreadable(key)
            await self._search(ctx, key, _query(projects[key]), fields="id", top=1)
        count = "1 project" if len(keys) == 1 else f"{len(keys)} projects"
        return CheckResult.success(f"{who} {count} can be read.")

    async def discover(self, ctx: YouTrackContext) -> list[Resource]:
        projects = await self._projects(ctx)
        return [
            Resource(
                id=key,
                name=f"{project.get('name') or key} ({project['shortName']})",
                description=project.get("description") or None,
                url=f"{ctx.config.site_url}/issues/{project['shortName']}",
            )
            for key, project in sorted(
                projects.items(), key=lambda entry: str(entry[1].get("name")).casefold()
            )
            if not project.get("archived")
        ]

    async def estimate(self, ctx: YouTrackContext) -> Estimate:
        projects = await self._projects(ctx)
        total = 0
        for key in ctx.config.projects:
            if key not in projects:
                raise _unreadable(key)
            query = _query(projects[key])
            if ctx.config.start_date:
                query += f" updated: {ctx.config.start_date.isoformat()} .. *"
            total += await self._count(ctx, query)
        note = "Comments are not counted." if ctx.config.comments else None
        return Estimate(items=total, note=note)

    # Sync ---------------------------------------------------------------------------------

    async def pull(self, ctx: YouTrackContext) -> AsyncIterator[Event]:
        if not ctx.config.projects:
            return
        cursor: dict[str, Any] = {"projects": dict(ctx.cursor.get("projects", {}))}
        zone = _zone(await self._me(ctx))
        projects = await self._projects(ctx)
        unreadable: list[PermissionLostError] = []
        for key in ctx.config.projects:
            try:
                if key not in projects:
                    raise _unreadable(key)
                async for event in self._pull_project(ctx, key, projects[key], zone, cursor):
                    yield event
            except PermissionLostError as error:
                # The other projects are still synchronized; the error is raised last.
                unreadable.append(error)
        if unreadable:
            raise unreadable[0]

    async def _pull_project(
        self,
        ctx: YouTrackContext,
        key: str,
        project: dict[str, Any],
        zone: tzinfo | None,
        cursor: dict[str, Any],
    ) -> AsyncIterator[Event]:
        """The issues of a project, oldest update first, with a checkpoint after each page.

        The search is repeated from the newest update read rather than paged with an ever
        growing ``$skip``, so that an issue updated during the sync, which moves to the end
        of the results, does not make another one slip between two pages.
        """
        state = dict(cursor["projects"].get(key, {}))
        cursor["projects"][key] = state
        bound: datetime | None = None
        if "updated" in state:
            bound = moment(state["updated"]) - OVERLAP
        first = None
        if ctx.config.start_date:
            # The day starts where the account is, as in the search of the estimate.
            first = datetime.combine(ctx.config.start_date, time(), zone or UTC)
            bound = max(bound or first, first)
        lookback = timedelta(0) if zone else UNKNOWN_ZONE_LOOKBACK
        # The update time of every issue emitted in this run.
        seen: dict[str, int] = {}
        skip = 0
        while True:
            query = _query(project)
            if bound is not None:
                # YouTrack reads search times in the time zone of the account.
                since = (bound - lookback).astimezone(zone or UTC)
                query += f" updated: {since:%Y-%m-%dT%H:%M:%S} .. *"
            issues = await self._search(
                ctx, key, f"{query} sort by: updated asc", fields=ISSUE_FIELDS, skip=skip
            )
            if skip and issues and issues[0]["id"] not in seen:
                # So many left the results that some were passed over: read them again.
                skip = 0
                continue
            for issue in issues:
                if seen.get(issue["id"]) != issue["updated"]:
                    seen[issue["id"]] = issue["updated"]
                    if first is not None and moment(issue["updated"]) < first:
                        continue
                    async for event in self._issue_events(ctx, issue):
                        yield event
            if issues:
                state["updated"] = max(state.get("updated", 0), issues[-1]["updated"])
            yield Checkpoint(cursor)
            if len(issues) < PAGE_SIZE:
                return
            newest = moment(issues[-1]["updated"]).replace(microsecond=0)
            if bound is None or newest > bound.replace(microsecond=0) + lookback:
                bound, skip = newest, 0
            else:
                # A whole page updated at the same moment: move on inside the results,
                # overlapping in case some of them leave while being read.
                skip += PAGE_SIZE // 2

    async def _issue_events(
        self, ctx: YouTrackContext, issue: dict[str, Any]
    ) -> AsyncIterator[Event]:
        hidden = is_restricted(issue)
        if hidden and not ctx.config.import_restricted:
            # Its comments go with it.
            yield ItemDelete(issue_external_id(issue["id"]))
            return
        yield ItemUpsert(issue_item(ctx.config.site_url, issue, hidden))
        if not ctx.config.comments:
            return
        for comment in await self._comments(ctx, issue["id"]):
            # A comment of a restricted issue is restricted too, also of one restricted since.
            restricted = (
                hidden or is_restricted(comment) or is_restricted(comment.get("issue") or {})
            )
            if comment.get("deleted") or (restricted and not ctx.config.import_restricted):
                yield ItemDelete(comment_external_id(issue["id"], comment["id"]))
            else:
                yield ItemUpsert(comment_item(ctx.config.site_url, issue, comment, restricted))

    async def _comments(self, ctx: YouTrackContext, issue_id: str) -> list[dict[str, Any]]:
        comments: list[dict[str, Any]] = []
        while True:
            response = await self._request(
                ctx,
                "GET",
                f"/issues/{issue_id}/comments",
                params={"fields": COMMENT_FIELDS, "$top": PAGE_SIZE, "$skip": len(comments)},
                allow=(404,),
            )
            # A 404 means the issue was deleted in the meantime.
            if response.status_code == 404:
                return comments
            page = _json(ctx, response)
            comments += page
            if len(page) < PAGE_SIZE:
                return comments

    # Actions ------------------------------------------------------------------------------

    @action(description="Create an issue in one of the projects of the connection.")
    async def create_issue(self, ctx: YouTrackContext, input: CreateIssueInput) -> CreatedIssue:
        _in_connection(ctx, input.project)
        projects = await self._projects(ctx)
        if input.project not in projects:
            raise _unreadable(input.project)
        fields: dict[str, Any] = {
            "project": {"id": projects[input.project]["id"]},
            "summary": input.summary,
        }
        if input.description.strip():
            fields["description"] = input.description
        response = await self._request(
            ctx,
            "POST",
            "/issues",
            params={"fields": "id,idReadable"},
            json=fields,
            allow=(400, 403, 404),
        )
        if response.status_code in (403, 404):
            raise PermissionLostError(
                f"The account cannot create issues in the project {input.project}.",
                fix="Give the account the Create Issue permission on the project in YouTrack.",
            )
        if response.status_code == 400:
            raise ConnectorError(
                f"YouTrack did not accept the issue: {_problem(response)}",
                fix="Check the fields the project requires, or create the issue in YouTrack.",
            )
        created = _json(ctx, response)
        return CreatedIssue(
            id=created["id"], key=created["idReadable"], url=_browse(ctx, created["idReadable"])
        )

    @action(description="Add a comment to an issue of the connection.", target=commented)
    async def add_comment(self, ctx: YouTrackContext, input: AddCommentInput) -> AddedComment:
        _in_connection(ctx, input.issue.rsplit("-", 1)[0])
        # An old ID still finds an issue that moved, so its project today is checked too.
        found = await self._request(
            ctx,
            "GET",
            f"/issues/{input.issue}",
            params={"fields": "id,project(shortName)"},
            allow=(403, 404),
        )
        project = ""
        if found.status_code == 200:
            project = (_json(ctx, found).get("project") or {}).get("shortName") or ""
        if project.upper() not in ctx.config.projects:
            raise PermissionLostError(
                f"There is no issue {input.issue} in the projects of the connection, "
                "or the account cannot see it.",
                fix="Check the ID, and give the account access to the project in YouTrack.",
            )
        response = await self._request(
            ctx,
            "POST",
            f"/issues/{input.issue}/comments",
            params={"fields": "id"},
            json={"text": input.text},
            allow=(400, 403, 404),
        )
        if response.status_code in (403, 404):
            raise PermissionLostError(
                f"The account cannot comment on the issue {input.issue}.",
                fix="Give the account the Create Comment permission on the project in YouTrack.",
            )
        if response.status_code == 400:
            raise ConnectorError(
                f"YouTrack did not accept the comment: {_problem(response)}",
                fix="Shorten the comment, or check that the issue still accepts comments.",
            )
        return AddedComment(id=_json(ctx, response)["id"], url=_browse(ctx, input.issue))

    # Requests -----------------------------------------------------------------------------

    async def _me(self, ctx: YouTrackContext) -> dict[str, Any]:
        response = await self._request(
            ctx,
            "GET",
            "/users/me",
            params={"fields": "login,fullName,guest,profiles(general(timezone(id)))"},
            allow=(404,),
        )
        if response.status_code == 404:
            raise _no_youtrack(ctx)
        return _json(ctx, response)

    async def _projects(self, ctx: YouTrackContext) -> dict[str, dict[str, Any]]:
        """The projects the account can see, by short name in upper case."""
        found: dict[str, dict[str, Any]] = {}
        skip = 0
        while True:
            response = await self._request(
                ctx,
                "GET",
                "/admin/projects",
                params={
                    "fields": "id,shortName,name,description,archived",
                    "$top": PAGE_SIZE,
                    "$skip": skip,
                },
            )
            page = _json(ctx, response)
            found.update({project["shortName"].upper(): project for project in page})
            if len(page) < PAGE_SIZE:
                return found
            skip += len(page)

    async def _search(
        self,
        ctx: YouTrackContext,
        key: str,
        query: str,
        *,
        fields: str,
        skip: int = 0,
        top: int = PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        response = await self._request(
            ctx,
            "GET",
            "/issues",
            params={"query": query, "fields": fields, "$top": top, "$skip": skip},
            allow=(400, 403, 404),
        )
        # An unknown or hidden project makes the query invalid.
        if response.status_code != 200:
            raise _unreadable(key)
        return _json(ctx, response)

    async def _count(self, ctx: YouTrackContext, query: str) -> int:
        for attempt in range(COUNT_ATTEMPTS):
            response = await self._request(
                ctx,
                "POST",
                "/issuesGetter/count",
                params={"fields": "count"},
                json={"query": query},
            )
            count = _json(ctx, response).get("count")
            # -1 while YouTrack is still counting.
            if count is not None and count >= 0:
                return count
            await ctx.sleep(attempt + 1)
        raise TransientError("YouTrack has not finished counting the issues yet.")

    async def _request(
        self, ctx: YouTrackContext, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        try:
            return await ctx.request(
                method,
                f"{ctx.config.site_url}/api{path}",
                headers={
                    "Authorization": f"Bearer {ctx.secrets.token.get_secret_value()}",
                    "Accept": "application/json",
                },
                **kwargs,
            )
        except AuthenticationError:
            raise AuthenticationError(
                "YouTrack rejected the token: it is wrong, or it was revoked.",
                fix=(
                    "Create a new permanent token with the YouTrack scope in your profile under "
                    "Account Security, and save it in the connection."
                ),
            ) from None


def _json(ctx: YouTrackContext, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        # A web page instead of data: the address does not lead to the REST API.
        raise _no_youtrack(ctx) from None


def _no_youtrack(ctx: YouTrackContext) -> InvalidConfigurationError:
    return InvalidConfigurationError(
        f"There is no YouTrack at {ctx.config.site_url}.",
        fix=(
            "Copy the address from your browser when YouTrack is open, up to the domain, "
            "or up to /youtrack when the address has it."
        ),
    )


def _zone(me: dict[str, Any]) -> tzinfo | None:
    general = (me.get("profiles") or {}).get("general") or {}
    name = (general.get("timezone") or {}).get("id")
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _query(project: dict[str, Any]) -> str:
    return f"project: {{{project['shortName']}}}"


def _browse(ctx: YouTrackContext, key: str) -> str:
    return f"{ctx.config.site_url}/issue/{key}"


def _in_connection(ctx: YouTrackContext, project: str) -> None:
    if project not in ctx.config.projects:
        raise InvalidConfigurationError(
            f"The project {project} is not part of this connection.",
            fix="Add it to the projects of the connection first.",
        )


def _problem(response: httpx.Response) -> str:
    """The reason of a refused request, as YouTrack words it."""
    try:
        body = response.json()
        reason = body.get("error_description") or body.get("error")
    except (ValueError, AttributeError):
        reason = None
    return str(reason or "no reason given")


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the project {key}.",
        fix=(
            "Check that the project still exists with this short name and that the account can "
            "read its issues, or remove it from the connection."
        ),
    )
