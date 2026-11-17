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
    ConnectorError,
    Context,
    Estimate,
    Event,
    InvalidConfigurationError,
    ItemDelete,
    ItemEvent,
    ItemUpsert,
    Manifest,
    PermissionLostError,
    Resource,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
    action,
    verify_hmac_sha256,
)

from .actions import (
    AddCommentInput,
    AddedComment,
    CreatedIssue,
    CreateIssueInput,
    TransitionedIssue,
    TransitionIssueInput,
    issue_target,
    text_to_adf,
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
from .webhook import Delivery, parse_delivery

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
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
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
        hidden = is_restricted(issue)
        if hidden and not ctx.config.import_restricted:
            # Its comments go with it.
            yield ItemDelete(issue_external_id(issue["id"]))
            return
        yield ItemUpsert(issue_item(ctx.config.site_url, issue, site.sprint_field, hidden))
        if not ctx.config.comments:
            return
        for comment in await self._comments(ctx, issue):
            # A comment of a restricted issue is restricted too.
            restricted = hidden or is_restricted(comment)
            if restricted and not ctx.config.import_restricted:
                yield ItemDelete(comment_external_id(issue["id"], comment["id"]))
            else:
                yield ItemUpsert(
                    comment_item(
                        ctx.config.site_url, issue["id"], issue["key"], comment, restricted
                    )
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
        return _Site(zone=zone, sprint_field=await self._sprint_field(ctx))

    async def _sprint_field(self, ctx: JiraContext) -> str | None:
        return sprint_field((await self._request(ctx, "GET", "/field")).json())

    async def handle_webhook(self, ctx: JiraContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming events cannot be trusted.",
                fix="Save in the connection the secret entered in the webhook settings in Jira.",
            )
        signature = request.header("X-Hub-Signature") or ""
        if not signature.startswith("sha256=") or not verify_hmac_sha256(
            secret.get_secret_value(), request.body, signature.removeprefix("sha256=")
        ):
            raise WebhookRejectedError(
                "The signature of the request does not match the webhook secret.",
                fix="Check that the webhook in Jira uses the secret saved in the connection.",
            )
        # Unique per delivery and kept on retries, as replay protection needs.
        delivery_id = request.header("X-Atlassian-Webhook-Identifier")
        if not delivery_id:
            raise WebhookRejectedError(
                "The request has no X-Atlassian-Webhook-Identifier header.", status_code=400
            )
        try:
            delivery = parse_delivery(request.json())
        except (KeyError, TypeError, AttributeError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a Jira event.", status_code=400
            ) from exc
        events = await self._webhook_events(ctx, delivery) if delivery else []
        return WebhookResult(events=events, delivery_id=delivery_id)

    async def _webhook_events(self, ctx: JiraContext, delivery: Delivery) -> list[ItemEvent]:
        """Events of an authenticated delivery. Whatever is out of scope yields nothing."""
        issue_id = issue_external_id(delivery.issue_id)
        if delivery.project not in ctx.config.projects:
            # An issue moved to a project that is not imported leaves the connection.
            return [ItemDelete(issue_id)] if delivery.moved else []

        if delivery.comment_id is None:
            if delivery.deleted:
                return [ItemDelete(issue_id)]
            sprint = await self._sprint_field(ctx)
            fields = [*ISSUE_FIELDS, sprint] if sprint else list(ISSUE_FIELDS)
            issue = await self._issue(ctx, delivery.issue_id, fields)
            if issue is None:
                return [ItemDelete(issue_id)]
            hidden = is_restricted(issue)
            if hidden and not ctx.config.import_restricted:
                return [ItemDelete(issue_id)]
            return [ItemUpsert(issue_item(ctx.config.site_url, issue, sprint, hidden))]

        if not ctx.config.comments:
            return []
        comment_id = comment_external_id(delivery.issue_id, delivery.comment_id)
        if delivery.deleted:
            return [ItemDelete(comment_id)]
        # A comment is hidden as well when its issue has a security level.
        issue = await self._issue(ctx, delivery.issue_id, ["security"])
        if issue is None:
            return [ItemDelete(comment_id)]
        hidden = is_restricted(issue)
        if hidden and not ctx.config.import_restricted:
            return [ItemDelete(comment_id)]
        response = await self._request(
            ctx,
            "GET",
            f"/issue/{delivery.issue_id}/comment/{delivery.comment_id}",
            allow=(404,),
        )
        if response.status_code == 404:
            return [ItemDelete(comment_id)]
        comment = response.json()
        restricted = hidden or is_restricted(comment)
        if restricted and not ctx.config.import_restricted:
            return [ItemDelete(comment_id)]
        return [
            ItemUpsert(
                comment_item(
                    ctx.config.site_url, delivery.issue_id, delivery.issue_key, comment, restricted
                )
            )
        ]

    @action(description="Create an issue in one of the projects of the connection.")
    async def create_issue(self, ctx: JiraContext, input: CreateIssueInput) -> CreatedIssue:
        _in_connection(ctx, input.project)
        fields: dict[str, Any] = {
            "project": {"key": input.project},
            "issuetype": {"name": input.issue_type},
            "summary": input.summary,
            "labels": input.labels,
        }
        if input.description.strip():
            fields["description"] = text_to_adf(input.description)
        response = await self._request(
            ctx, "POST", "/issue", json={"fields": fields}, allow=(400, 403, 404)
        )
        if response.status_code in (403, 404):
            raise PermissionLostError(
                f"The account cannot create issues in the project {input.project}.",
                fix="Give the account the Create issues permission on the project in Jira.",
            )
        if response.status_code == 400:
            raise ConnectorError(
                f"Jira did not accept the issue: {_problems(response)}",
                fix="Check the issue type and the fields the project requires.",
            )
        created = response.json()
        return CreatedIssue(id=created["id"], key=created["key"], url=_browse(ctx, created["key"]))

    @action(description="Add a comment to an issue of the connection.", target=issue_target)
    async def add_comment(self, ctx: JiraContext, input: AddCommentInput) -> AddedComment:
        _in_connection(ctx, _project_of(input.issue))
        response = await self._request(
            ctx,
            "POST",
            f"/issue/{input.issue}/comment",
            json={"body": text_to_adf(input.body)},
            allow=(400, 403, 404, 413),
        )
        if response.status_code in (403, 404):
            raise _cannot_change(input.issue, "comment on it", "Add comments")
        if response.status_code in (400, 413):
            raise ConnectorError(
                f"Jira did not accept the comment: {_problems(response)}",
                fix="Shorten the comment, or check that the issue still accepts comments.",
            )
        comment_id = response.json()["id"]
        return AddedComment(
            id=comment_id, url=f"{_browse(ctx, input.issue)}?focusedCommentId={comment_id}"
        )

    @action(
        description="Move an issue of the connection to another status of its workflow.",
        target=issue_target,
    )
    async def transition_issue(
        self, ctx: JiraContext, input: TransitionIssueInput
    ) -> TransitionedIssue:
        _in_connection(ctx, _project_of(input.issue))
        path = f"/issue/{input.issue}/transitions"
        listed = await self._request(ctx, "GET", path, allow=(404,))
        if listed.status_code == 404:
            raise _cannot_change(input.issue, "see it", "Browse projects")
        transitions = listed.json().get("transitions") or []
        wanted = input.transition.strip().casefold()
        chosen = next(
            (
                transition
                for transition in transitions
                if wanted
                in (
                    str(transition.get("id")),
                    str(transition.get("name", "")).casefold(),
                    str((transition.get("to") or {}).get("name", "")).casefold(),
                )
            ),
            None,
        )
        if chosen is None:
            names = ", ".join(transition["name"] for transition in transitions) or "none"
            raise ConnectorError(
                f"The issue {input.issue} cannot move with '{input.transition}' now. "
                f"Available transitions: {names}.",
                fix="Use one of the available transitions.",
            )
        moved = await self._request(
            ctx,
            "POST",
            path,
            json={"transition": {"id": str(chosen["id"])}},
            allow=(400, 403, 404, 409),
        )
        if moved.status_code in (403, 404):
            raise _cannot_change(input.issue, "transition it", "Transition issues")
        if moved.status_code in (400, 409):
            raise ConnectorError(
                f"Jira did not apply the transition: {_problems(moved)}",
                fix=(
                    "Transitions that ask for more fields cannot be applied from Syna; "
                    "move the issue in Jira."
                ),
            )
        status = (chosen.get("to") or {}).get("name") or chosen["name"]
        return TransitionedIssue(key=input.issue, status=status, url=_browse(ctx, input.issue))

    async def _issue(
        self, ctx: JiraContext, issue_id: str, fields: list[str]
    ) -> dict[str, Any] | None:
        """Some fields of one issue, or None when it is gone or hidden from the account."""
        response = await self._request(
            ctx, "GET", f"/issue/{issue_id}", params={"fields": ",".join(fields)}, allow=(404,)
        )
        return None if response.status_code == 404 else response.json()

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


def _browse(ctx: JiraContext, key: str) -> str:
    return f"{ctx.config.site_url}/browse/{key}"


def _project_of(issue_key: str) -> str:
    return issue_key.rsplit("-", 1)[0]


def _in_connection(ctx: JiraContext, project: str) -> None:
    if project not in ctx.config.projects:
        raise InvalidConfigurationError(
            f"The project {project} is not part of this connection.",
            fix="Add it to the projects of the connection first.",
        )


def _cannot_change(issue: str, what: str, permission: str) -> PermissionLostError:
    return PermissionLostError(
        f"There is no issue {issue}, or the account cannot {what}.",
        fix=f"Check the key, and give the account the {permission} permission in Jira.",
    )


def _problems(response: httpx.Response) -> str:
    """The error messages of a Jira answer, as one sentence."""
    try:
        body = response.json()
        messages = [*body.get("errorMessages", []), *body.get("errors", {}).values()]
    except (ValueError, AttributeError):
        messages = []
    return " ".join(str(message).rstrip(".") + "." for message in messages) or "no reason given."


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
