"""The Linear connector."""

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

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
    RateLimitedError,
    Resource,
    WebhookRejectedError,
    WebhookRequest,
    WebhookResult,
    action,
    verify_hmac_sha256,
)

from .actions import (
    PRIORITIES,
    AddCommentInput,
    AddedComment,
    CreatedIssue,
    CreateIssueInput,
    commented,
)
from .config import LinearConfig, LinearSecrets
from .mapping import (
    COMMENT_FIELDS,
    ISSUE_FIELDS,
    comment_external_id,
    comment_item,
    is_restricted,
    issue_external_id,
    issue_item,
)
from .version import __version__

URL = "https://api.linear.app/graphql"
#: Pages are sized so that a query stays far from the complexity limit of Linear.
ISSUE_PAGE = 50
COMMENT_PAGE = 100
#: A sync starts this far before the newest change it has seen. Reading twice is harmless.
OVERLAP = timedelta(minutes=5)
#: How far the timestamp of a webhook may be from now, as Linear recommends.
WEBHOOK_TOLERANCE = timedelta(seconds=60)

TEAMS = """
query Teams($filter: TeamFilter, $after: String) {
  viewer { name organization { name urlKey } }
  teams(first: 100, filter: $filter, after: $after) {
    nodes { id key name description visibility issueCount }
    pageInfo { hasNextPage endCursor }
  }
}
"""
ISSUES = f"""
query Issues($filter: IssueFilter, $after: String, $archived: Boolean) {{
  issues(first: {ISSUE_PAGE}, after: $after, filter: $filter, includeArchived: $archived,
         orderBy: updatedAt) {{
    nodes {{ {ISSUE_FIELDS} }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}
"""
COMMENTS = f"""
query Comments($filter: CommentFilter, $after: String, $archived: Boolean) {{
  comments(first: {COMMENT_PAGE}, after: $after, filter: $filter, includeArchived: $archived,
           orderBy: updatedAt) {{
    nodes {{ {COMMENT_FIELDS} }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}
"""
ISSUE_IDS = """
query IssueIds($filter: IssueFilter, $after: String) {
  issues(first: 250, after: $after, filter: $filter, includeArchived: true) {
    nodes { id }
    pageInfo { hasNextPage endCursor }
  }
}
"""
ISSUE = f"query Issue($id: String!) {{ issue(id: $id) {{ {ISSUE_FIELDS} }} }}"
COMMENT = f"query Comment($id: String!) {{ comment(id: $id) {{ {COMMENT_FIELDS} }} }}"

type LinearContext = Context[LinearConfig, LinearSecrets]


def _now() -> datetime:
    return datetime.now(UTC)


class LinearConnector(Connector[LinearConfig, LinearSecrets]):
    manifest = Manifest(
        key="linear",
        name="Linear",
        description="Imports issues and their comments from Linear teams.",
        version=__version__,
        config_model=LinearConfig,
        secrets_model=LinearSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="teams",
    )

    async def check(self, ctx: LinearContext) -> CheckResult:
        keys = ctx.config.teams
        viewer, found = await self._teams(ctx, keys or None)
        organization = viewer["organization"]["name"]
        who = f"Connected as {viewer.get('name') or 'the account'} to {organization}."
        if not keys:
            return CheckResult.success(f"{who} Choose the teams to import.")
        missing = [key for key in keys if key not in found]
        if missing:
            return CheckResult.failure(
                f"The account cannot see {'the team' if len(missing) == 1 else 'the teams'} "
                f"{', '.join(missing)}.",
                fix=(
                    "Check the key (it is the prefix of the issues of the team), and make sure "
                    "the owner of the API key is a member of the team, or remove it from the "
                    "connection."
                ),
            )
        count = "1 team" if len(keys) == 1 else f"{len(keys)} teams"
        message = f"{who} {count} can be read."
        if not ctx.config.import_restricted:
            private = [key for key in keys if is_restricted(found[key])]
            if private:
                message += (
                    f" Private teams are left out unless restricted content is imported: "
                    f"{', '.join(private)}."
                )
        return CheckResult.success(message)

    async def discover(self, ctx: LinearContext) -> list[Resource]:
        viewer, found = await self._teams(ctx)
        url_key = viewer["organization"]["urlKey"]
        return [
            Resource(
                id=team["key"],
                name=f"{team['name']} ({team['key']})",
                description=team.get("description")
                or ("Private team." if is_restricted(team) else None),
                url=f"https://linear.app/{url_key}/team/{team['key']}",
            )
            for team in sorted(found.values(), key=lambda team: team["name"].casefold())
        ]

    async def estimate(self, ctx: LinearContext) -> Estimate:
        _, found = await self._teams(ctx, ctx.config.teams or None)
        total = 0
        for key in ctx.config.teams:
            if key not in found:
                raise _unreadable(key)
            total += found[key]["issueCount"]
        notes = ["The count includes archived issues."]
        if ctx.config.comments:
            notes.append("Comments are not counted.")
        return Estimate(items=total, note=" ".join(notes))

    # Sync ---------------------------------------------------------------------------------

    async def pull(self, ctx: LinearContext) -> AsyncIterator[Event]:
        if not ctx.config.teams:
            return
        _, found = await self._teams(ctx, ctx.config.teams)
        cursor: dict[str, Any] = {
            "teams": {key: dict(state) for key, state in ctx.cursor.get("teams", {}).items()}
        }
        unreadable: list[PermissionLostError] = []
        for key in ctx.config.teams:
            if key not in found:
                unreadable.append(_unreadable(key))
                continue
            async for event in self._pull_team(ctx, found[key], cursor):
                yield event
        if unreadable:
            raise unreadable[0]

    async def _pull_team(
        self, ctx: LinearContext, team: dict[str, Any], cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        key = team["key"]
        mode = _mode(ctx, team)
        state = dict(cursor["teams"].get(key, {}))
        previous = state.get("mode")
        if previous != mode:
            # The team became private or public, or the setting changed: what was read
            # before carries the wrong mark, so the team is read again from the start.
            if mode == "skip" and previous is not None:
                async for event in self._purge(ctx, key):
                    yield event
            state = {"mode": mode}
        cursor["teams"][key] = state
        if mode != "skip":
            scope = {"team": {"key": {"eq": key}}}
            async for event in self._stream(
                ctx, cursor, state, "issues", ISSUES, "issues", scope, self._issue_events
            ):
                yield event
            if ctx.config.comments:
                async for event in self._stream(
                    ctx,
                    cursor,
                    state,
                    "comments",
                    COMMENTS,
                    "comments",
                    {"issue": scope},
                    self._comment_events,
                ):
                    yield event
        yield Checkpoint(cursor)

    async def _stream(
        self,
        ctx: LinearContext,
        cursor: dict[str, Any],
        state: dict[str, Any],
        name: str,
        query: str,
        root: str,
        scope: dict[str, Any],
        handle: Any,
    ) -> AsyncIterator[Event]:
        """One listing of a team, newest change first, with a checkpoint after each page.

        Linear lists the newest first, so the position of a run in progress is the page it
        reached and the newest change it saw, kept apart from where the previous run ended
        (``since``). Only a run that reaches the end moves ``since`` forward.
        """
        position = state.setdefault(name, {})
        since: str | None = position.get("since")
        after: str | None = position.get("after")
        newest: str | None = position.get("newest")
        started = _now()
        window: dict[str, Any] = {}
        if since:
            window = {"updatedAt": {"gte": since}}
        elif ctx.config.start_date:
            window = {"updatedAt": {"gte": f"{ctx.config.start_date.isoformat()}T00:00:00.000Z"}}
        # A page cursor kept from an earlier run may no longer be valid: Linear then refuses
        # it, and the run starts again from the top of the same window, once.
        stored = after is not None
        while True:
            try:
                data = await self._graphql(
                    ctx,
                    query,
                    {
                        "filter": {**scope, **window},
                        "after": after,
                        # Archived items only matter to a sync that starts from known ones.
                        "archived": since is not None,
                    },
                )
            except _InvalidArgument:
                if not stored:
                    raise
                ctx.logger.info("The saved page cursor was refused, starting the listing again")
                after, newest, stored = None, None, False
                position.pop("after", None)
                position.pop("newest", None)
                continue
            stored = False
            nodes = data[root]["nodes"]
            for node in nodes:
                for event in await handle(ctx, node):
                    yield event
            if nodes and newest is None:
                newest = nodes[0]["updatedAt"]
            info = data[root]["pageInfo"]
            if not info["hasNextPage"]:
                break
            after = info["endCursor"]
            position.update(after=after, newest=newest)
            yield Checkpoint(cursor)
        if newest:
            finished = _format(_parse(newest) - OVERLAP)
        else:
            finished = since or _format(started - OVERLAP)
        state[name] = {"since": finished}
        yield Checkpoint(cursor)

    async def _purge(self, ctx: LinearContext, key: str) -> AsyncIterator[Event]:
        """Remove every issue of a team, with its comments."""
        after: str | None = None
        while True:
            data = await self._graphql(
                ctx, ISSUE_IDS, {"filter": {"team": {"key": {"eq": key}}}, "after": after}
            )
            for node in data["issues"]["nodes"]:
                yield ItemDelete(issue_external_id(node["id"]))
            info = data["issues"]["pageInfo"]
            if not info["hasNextPage"]:
                return
            after = info["endCursor"]

    async def _issue_events(self, ctx: LinearContext, data: dict[str, Any]) -> list[ItemEvent]:
        """Events of an issue read with ``ISSUE_FIELDS``."""
        issue_id = issue_external_id(data["id"])
        team = data["team"]
        if (
            data.get("archivedAt")
            or data.get("trashed")
            or team["key"] not in ctx.config.teams
            # Its comments go with it.
            or (is_restricted(team) and not ctx.config.import_restricted)
        ):
            return [ItemDelete(issue_id)]
        return [ItemUpsert(issue_item(data, is_restricted(team)))]

    async def _comment_events(self, ctx: LinearContext, data: dict[str, Any]) -> list[ItemEvent]:
        """Events of a comment read with ``COMMENT_FIELDS``."""
        issue = data.get("issue")
        if issue is None:
            # A comment on a project or a document.
            return []
        comment_id = comment_external_id(data["id"])
        team = issue["team"]
        if (
            data.get("archivedAt")
            or issue.get("archivedAt")
            or issue.get("trashed")
            or team["key"] not in ctx.config.teams
            # A comment of a private issue is private too.
            or (is_restricted(team) and not ctx.config.import_restricted)
        ):
            return [ItemDelete(comment_id)]
        return [ItemUpsert(comment_item(data, is_restricted(team)))]

    # Webhooks -----------------------------------------------------------------------------

    async def handle_webhook(self, ctx: LinearContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming events cannot be trusted.",
                fix="Save in the connection the signing secret Linear shows for the webhook.",
            )
        if not verify_hmac_sha256(
            secret.get_secret_value(), request.body, request.header("Linear-Signature")
        ):
            raise WebhookRejectedError(
                "The signature of the request does not match the webhook secret.",
                fix="Check that the webhook in Linear uses the secret saved in the connection.",
            )
        # Unique per delivery and kept on retries, as replay protection needs.
        delivery_id = request.header("Linear-Delivery")
        if not delivery_id:
            raise WebhookRejectedError(
                "The request has no Linear-Delivery header.", status_code=400
            )
        payload = request.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise WebhookRejectedError(
                "The request does not look like a Linear event.", status_code=400
            )
        stamp = payload.get("webhookTimestamp")
        if stamp is not None:
            try:
                sent = datetime.fromtimestamp(float(stamp) / 1000, UTC)
            except (TypeError, ValueError, OverflowError, OSError):
                raise WebhookRejectedError(
                    "The request does not look like a Linear event.", status_code=400
                ) from None
            if abs(_now() - sent) > WEBHOOK_TOLERANCE:
                raise WebhookRejectedError(
                    "The request is too old (or its clock is wrong), so it may be a replay.",
                    fix="Check the clock of the server that runs Syna.",
                )
        events = await self._webhook_events(ctx, payload)
        return WebhookResult(events=events, delivery_id=delivery_id)

    async def _webhook_events(self, ctx: LinearContext, payload: dict[str, Any]) -> list[ItemEvent]:
        """Events of an authenticated delivery. Whatever is out of scope yields nothing."""
        kind, action_name, data = payload.get("type"), payload.get("action"), payload["data"]
        if kind not in ("Issue", "Comment") or action_name not in ("create", "update", "remove"):
            return []
        try:
            entity_id = str(data["id"])
        except KeyError:
            raise WebhookRejectedError(
                "The request does not look like a Linear event.", status_code=400
            ) from None

        if kind == "Comment":
            comment_id = comment_external_id(entity_id)
            if action_name == "remove":
                return [ItemDelete(comment_id)]
            if not ctx.config.comments:
                return []
            comment = await self._graphql(ctx, COMMENT, {"id": entity_id}, missing_ok=True)
            if comment is None:
                return [ItemDelete(comment_id)]
            return await self._comment_events(ctx, comment["comment"])

        issue_id = issue_external_id(entity_id)
        if action_name == "remove":
            return [ItemDelete(issue_id)]
        team = (data.get("team") or {}).get("key")
        if team and team not in ctx.config.teams:
            # An update that changes the team may be a move out of the connection.
            moved = "teamId" in (payload.get("updatedFrom") or {})
            return [ItemDelete(issue_id)] if moved else []
        issue = await self._graphql(ctx, ISSUE, {"id": entity_id}, missing_ok=True)
        if issue is None:
            return [ItemDelete(issue_id)]
        return await self._issue_events(ctx, issue["issue"])

    # Actions ------------------------------------------------------------------------------

    @action(description="Create an issue in one of the teams of the connection.")
    async def create_issue(self, ctx: LinearContext, input: CreateIssueInput) -> CreatedIssue:
        _in_connection(ctx, input.team)
        _, found = await self._teams(ctx, [input.team])
        if input.team not in found:
            raise PermissionLostError(
                f"The account cannot see the team {input.team}.",
                fix="Make the owner of the API key a member of the team.",
            )
        fields: dict[str, Any] = {"teamId": found[input.team]["id"], "title": input.title}
        if input.description.strip():
            fields["description"] = input.description
        if input.priority is not None:
            fields["priority"] = PRIORITIES[input.priority]
        if input.assignee:
            fields["assigneeId"] = await self._person(ctx, input.assignee)
        if input.labels:
            fields["labelIds"] = await self._labels(ctx, input.team, input.labels)
        data = await self._graphql(
            ctx,
            "mutation($input: IssueCreateInput!) { issueCreate(input: $input) "
            "{ success issue { id identifier url } } }",
            {"input": fields},
            write=True,
        )
        created = data["issueCreate"]
        if not created["success"]:
            raise ConnectorError(
                "Linear did not create the issue.",
                fix="Check the fields the team requires, then try again.",
            )
        issue = created["issue"]
        return CreatedIssue(id=issue["id"], identifier=issue["identifier"], url=issue["url"])

    @action(description="Add a comment to an issue of the connection.", target=commented)
    async def add_comment(self, ctx: LinearContext, input: AddCommentInput) -> AddedComment:
        _in_connection(ctx, input.issue.rsplit("-", 1)[0])
        data = await self._graphql(
            ctx,
            "query($id: String!) { issue(id: $id) { id team { key } } }",
            {"id": input.issue},
            missing_ok=True,
        )
        if data is None or data["issue"]["team"]["key"] not in ctx.config.teams:
            raise PermissionLostError(
                f"There is no issue {input.issue}, or the account cannot see it.",
                fix="Check the identifier, and make the owner of the API key a member of the team.",
            )
        result = await self._graphql(
            ctx,
            "mutation($input: CommentCreateInput!) { commentCreate(input: $input) "
            "{ success comment { id url } } }",
            {"input": {"issueId": data["issue"]["id"], "body": input.body}},
            write=True,
        )
        created = result["commentCreate"]
        if not created["success"]:
            raise ConnectorError(
                "Linear did not add the comment.",
                fix="Shorten the comment, or check that the issue still accepts comments.",
            )
        return AddedComment(id=created["comment"]["id"], url=created["comment"]["url"])

    async def _person(self, ctx: LinearContext, email: str) -> str:
        data = await self._graphql(
            ctx,
            "query($filter: UserFilter) { users(first: 2, filter: $filter) { nodes { id } } }",
            {"filter": {"email": {"eqIgnoreCase": email.strip()}}},
        )
        users = data["users"]["nodes"]
        if len(users) != 1:
            raise ConnectorError(
                f"There is no member of the workspace with the email {email}.",
                fix="Use the email address the person signs in to Linear with.",
            )
        return users[0]["id"]

    async def _labels(self, ctx: LinearContext, team: str, names: list[str]) -> list[str]:
        data = await self._graphql(
            ctx,
            "query($filter: IssueLabelFilter) { issueLabels(first: 100, filter: $filter) "
            "{ nodes { id name team { key } } } }",
            {"filter": {"name": {"in": names}}},
        )
        chosen: dict[str, str] = {}
        for label in data["issueLabels"]["nodes"]:
            owner = (label.get("team") or {}).get("key")
            # A label of the team wins over a workspace label of the same name.
            if owner == team or (owner is None and label["name"] not in chosen):
                chosen[label["name"]] = label["id"]
        missing = [name for name in names if name not in chosen]
        if missing:
            raise ConnectorError(
                f"There is no label named {', '.join(repr(name) for name in missing)} "
                f"for the team {team}.",
                fix="Create the label in Linear first, or use the name of an existing one.",
            )
        return [chosen[name] for name in names]

    # Requests -----------------------------------------------------------------------------

    async def _teams(
        self, ctx: LinearContext, keys: list[str] | None = None
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """The workspace the key belongs to, and the teams it can see (all, or among ``keys``)."""
        found: dict[str, dict[str, Any]] = {}
        after: str | None = None
        while True:
            variables: dict[str, Any] = {"after": after}
            if keys:
                variables["filter"] = {"key": {"in": keys}}
            data = await self._graphql(ctx, TEAMS, variables)
            found.update({team["key"]: team for team in data["teams"]["nodes"]})
            info = data["teams"]["pageInfo"]
            if not info["hasNextPage"]:
                return data["viewer"], found
            after = info["endCursor"]

    async def _graphql(
        self,
        ctx: LinearContext,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        write: bool = False,
        missing_ok: bool = False,
    ) -> dict[str, Any] | None:
        """Run a query and return its data. A write is never repeated after a failure.

        With ``missing_ok``, an object that does not exist (or that the key cannot see)
        gives ``None`` instead of an error.
        """
        try:
            response = await ctx.request(
                "POST",
                URL,
                json={"query": query, "variables": variables or {}},
                headers={
                    "Authorization": ctx.secrets.api_key.get_secret_value(),
                    "Content-Type": "application/json",
                },
                allow=(400,),
                retries=0 if write else 3,
            )
        except AuthenticationError:
            raise _rejected() from None
        try:
            body = response.json()
        except ValueError:
            raise ConnectorError(
                "Linear answered with something that is not a result.",
                fix="Try again in a few minutes.",
            ) from None
        errors = body.get("errors") if isinstance(body, dict) else None
        if errors or response.status_code == 400:
            first = (errors or [{}])[0]
            if missing_ok and _not_found(first):
                return None
            raise _error_for(first, response)
        return body["data"]


class _InvalidArgument(ConnectorError):
    """Linear refused an argument of the query, such as a page cursor it no longer knows."""


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _format(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _mode(ctx: LinearContext, team: dict[str, Any]) -> str:
    """How the content of a team is imported: as it is, marked as restricted, or not at all."""
    if not is_restricted(team):
        return "open"
    return "import" if ctx.config.import_restricted else "skip"


def _in_connection(ctx: LinearContext, team: str) -> None:
    if team not in ctx.config.teams:
        raise InvalidConfigurationError(
            f"The team {team} is not part of this connection.",
            fix="Add it to the teams of the connection first.",
        )


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the team {key}.",
        fix=(
            "Check that the team still exists with this key and that the owner of the API key "
            "is a member of it, or remove it from the connection."
        ),
    )


def _rejected() -> AuthenticationError:
    return AuthenticationError(
        "Linear rejected the API key: it is wrong, or it was revoked.",
        fix=(
            "Create a new personal API key in Linear under Settings, Account, Security & access, "
            "and save it in the connection."
        ),
    )


def _codes(error: dict[str, Any]) -> str:
    extensions = error.get("extensions") or {}
    return f"{extensions.get('code', '')} {extensions.get('type', '')}".lower()


def _not_found(error: dict[str, Any]) -> bool:
    return "not found" in str(error.get("message", "")).lower() or "not_found" in _codes(error)


def _error_for(error: dict[str, Any], response: httpx.Response) -> ConnectorError:
    """The error a failed query stands for, in words an admin understands."""
    codes = _codes(error)
    if "ratelimit" in codes:
        return RateLimitedError(retry_after=_retry_after(response))
    if "authentication" in codes or response.status_code == 401:
        return _rejected()
    if "forbidden" in codes or "permission" in codes:
        return PermissionLostError(
            "The API key is not allowed to read or change this in Linear.",
            fix="Use the key of an account that is a member of the team, then retry.",
        )
    message = (error.get("extensions") or {}).get("userPresentableMessage") or error.get("message")
    if "invalid input" in codes or "invalid_input" in codes or "bad_user_input" in codes:
        return _InvalidArgument(
            f"Linear refused the request: {message or 'invalid argument'}",
            fix="If this keeps happening, check the settings of the connection.",
        )
    return ConnectorError(
        f"Linear refused the request: {message or 'no reason given'}",
        fix="If this keeps happening, check the settings of the connection.",
    )


def _retry_after(response: httpx.Response) -> float:
    """Seconds to wait, from the headers Linear sends with a rate limit."""
    headers = response.headers
    try:
        if "retry-after" in headers:
            return max(0.0, float(headers["retry-after"]))
        if "x-ratelimit-requests-reset" in headers:
            reset = float(headers["x-ratelimit-requests-reset"]) / 1000
            return max(0.0, reset - time.time()) + 1.0
    except ValueError:
        pass
    return 60.0
