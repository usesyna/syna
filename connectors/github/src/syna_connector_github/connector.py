"""The GitHub connector."""

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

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

from .actions import AddCommentInput, AddedComment, CreatedIssue, CreateIssueInput, commented
from .config import GitHubConfig, GitHubSecrets
from .mapping import Repository, comment_item, is_pull_request_comment, issue_item
from .version import __version__
from .webhook import webhook_events

PER_PAGE = 100

type GitHubContext = Context[GitHubConfig, GitHubSecrets]


class GitHubConnector(Connector[GitHubConfig, GitHubSecrets]):
    manifest = Manifest(
        key="github",
        name="GitHub",
        description="Imports issues, pull requests and their comments from GitHub repositories.",
        version=__version__,
        config_model=GitHubConfig,
        secrets_model=GitHubSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="repositories",
    )

    async def check(self, ctx: GitHubContext) -> CheckResult:
        # Installation tokens cannot call /user; the repositories below still prove they work.
        user = await self._request(ctx, "GET", "/user", allow=(403,))
        who = f"Connected as {user.json()['login']}." if user.status_code == 200 else "Connected."
        names = ctx.config.repositories
        if not names:
            return CheckResult.success(f"{who} Choose the repositories to import.")
        for name in names:
            await self._read(ctx, name)
            try:
                await self._read(ctx, name, "/issues", per_page=1)
            except PermissionLostError:
                return CheckResult.failure(
                    f"The token can see the repository {name} but cannot read its issues.",
                    fix="Grant the token read access to Issues and Pull requests on GitHub.",
                )
        count = "1 repository" if len(names) == 1 else f"{len(names)} repositories"
        return CheckResult.success(f"{who} {count} can be read.")

    async def discover(self, ctx: GitHubContext) -> list[Resource]:
        pages = ctx.paginate(
            f"{ctx.config.api_url}/user/repos",
            params={"per_page": PER_PAGE, "sort": "full_name"},
            headers=_headers(ctx),
        )
        return [
            Resource(
                id=repository["full_name"],
                name=repository["full_name"],
                description=repository.get("description"),
                url=repository["html_url"],
            )
            async for response in pages
            for repository in response.json()
        ]

    async def estimate(self, ctx: GitHubContext) -> Estimate:
        config = ctx.config
        since = _start(config)
        total = 0
        for name in config.repositories:
            for kind, wanted in (("issue", config.issues), ("pr", config.pull_requests)):
                if not wanted:
                    continue
                query = f"repo:{name} is:{kind}"
                if config.start_date:
                    query += f" updated:>={config.start_date.isoformat()}"
                found = await self._request(
                    ctx, "GET", "/search/issues", params={"q": query, "per_page": 1}, allow=(422,)
                )
                if found.status_code == 422:
                    raise _unreadable(name)
                total += found.json()["total_count"]
            if config.comments:
                params = {"since": since} if since else {}
                total += _count(
                    await self._read(ctx, name, "/issues/comments", per_page=1, **params)
                )
        note = None
        if config.comments and not (config.issues and config.pull_requests):
            note = "Comments are counted for issues and pull requests together."
        return Estimate(items=total, note=note)

    async def pull(self, ctx: GitHubContext) -> AsyncIterator[Event]:
        cursor: dict[str, Any] = {"repositories": dict(ctx.cursor.get("repositories", {}))}
        unreadable: list[PermissionLostError] = []
        for name in ctx.config.repositories:
            try:
                async for event in self._pull_repository(ctx, name, cursor):
                    yield event
            except PermissionLostError as error:
                # The other repositories are still synchronized; the error is raised last.
                unreadable.append(error)
        if unreadable:
            raise unreadable[0]

    async def handle_webhook(self, ctx: GitHubContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming events cannot be trusted.",
                fix="Save in the connection the secret entered in the webhook settings on GitHub.",
            )
        signature = request.header("X-Hub-Signature-256") or ""
        if not signature.startswith("sha256=") or not verify_hmac_sha256(
            secret.get_secret_value(), request.body, signature.removeprefix("sha256=")
        ):
            raise WebhookRejectedError(
                "The signature of the request does not match the webhook secret.",
                fix="Check that the webhook on GitHub uses the secret saved in the connection.",
            )
        delivery = request.header("X-GitHub-Delivery")
        if not delivery:
            raise WebhookRejectedError(
                "The request has no X-GitHub-Delivery header.", status_code=400
            )
        try:
            events = webhook_events(ctx.config, request.header("X-GitHub-Event"), request.json())
        except (KeyError, TypeError, ValueError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a GitHub event.", status_code=400
            ) from exc
        return WebhookResult(events=events, delivery_id=delivery)

    @action(description="Create an issue in one of the repositories of the connection.")
    async def create_issue(self, ctx: GitHubContext, input: CreateIssueInput) -> CreatedIssue:
        created = await self._write(
            ctx,
            input.repository,
            "/issues",
            {"title": input.title, "body": input.body, "labels": input.labels},
            refused=f"The token cannot create issues in the repository {input.repository}.",
        )
        return CreatedIssue(number=created["number"], url=created["html_url"])

    @action(description="Add a comment to an issue or a pull request.", target=commented)
    async def add_comment(self, ctx: GitHubContext, input: AddCommentInput) -> AddedComment:
        created = await self._write(
            ctx,
            input.repository,
            f"/issues/{input.number}/comments",
            {"body": input.body},
            refused=(
                f"There is no issue or pull request #{input.number} in the repository "
                f"{input.repository}, or the token cannot comment on it."
            ),
        )
        return AddedComment(id=created["id"], url=created["html_url"])

    async def _write(
        self, ctx: GitHubContext, repository: str, path: str, body: dict[str, Any], *, refused: str
    ) -> dict[str, Any]:
        """POST to a repository of the connection and return the created object."""
        if repository.lower() not in {name.lower() for name in ctx.config.repositories}:
            raise InvalidConfigurationError(
                f"The repository {repository} is not part of this connection.",
                fix="Add it to the repositories of the connection first.",
            )
        response = await self._request(
            ctx, "POST", f"/repos/{repository}{path}", json=body, allow=(403, 404, 410, 422)
        )
        if response.status_code in (403, 404):
            raise PermissionLostError(
                refused, fix="Grant the token write access to Issues on GitHub."
            )
        if response.status_code == 410:
            raise ConnectorError(
                f"Issues are turned off in the repository {repository}.",
                fix="Turn issues on in the settings of the repository on GitHub.",
            )
        if response.status_code == 422:
            raise ConnectorError(
                f"GitHub did not accept the request: {response.json().get('message', 'invalid')}.",
                fix="Check that the labels exist and that the conversation is not locked.",
            )
        return response.json()

    async def _pull_repository(
        self, ctx: GitHubContext, name: str, cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        config = ctx.config
        repository = Repository.from_api((await self._read(ctx, name)).json())
        state = dict(cursor["repositories"].get(name.lower(), {}))
        cursor["repositories"][name.lower()] = state
        # The name returned by GitHub is the current one, even after a rename.
        name = repository.full_name

        if config.issues or config.pull_requests:
            # This listing returns issues and pull requests alike.
            start = state.get("issues") or _start(config)
            async for records, since in self._changed(ctx, name, "/issues", start, state="all"):
                for record in records:
                    pull_request = "pull_request" in record
                    if config.pull_requests if pull_request else config.issues:
                        yield ItemUpsert(issue_item(repository, record, pull_request=pull_request))
                if since:
                    state["issues"] = since
                yield Checkpoint(cursor)

        if config.comments:
            start = state.get("comments") or _start(config)
            async for records, since in self._changed(ctx, name, "/issues/comments", start):
                for record in records:
                    on_pull_request = is_pull_request_comment(record)
                    if config.pull_requests if on_pull_request else config.issues:
                        yield ItemUpsert(comment_item(repository, record))
                if since:
                    state["comments"] = since
                yield Checkpoint(cursor)

    async def _changed(
        self, ctx: GitHubContext, repository: str, path: str, since: str | None, **params: Any
    ) -> AsyncIterator[tuple[list[dict[str, Any]], str | None]]:
        """Yield pages of records updated at or after ``since``, oldest first.

        Each page comes with the timestamp to resume from. Instead of walking page numbers,
        which skip records when one of them is updated in the meantime and moves to the end
        of the list, every request restarts from the last timestamp seen. Records sharing
        that timestamp come back once more and are filtered out.
        """
        page = 1
        seen_at_since: set[int] = set()
        while True:
            query = {**params, "sort": "updated", "direction": "asc", "per_page": PER_PAGE}
            if since:
                query["since"] = since
            if page > 1:
                query["page"] = page
            records = (await self._read(ctx, repository, path, **query)).json()
            fresh = [record for record in records if record["id"] not in seen_at_since]
            if records:
                last = records[-1]["updated_at"]
                if last != since:
                    since, page, seen_at_since = last, 1, set()
                else:
                    # A full page of records updated in the same second: keep paging.
                    page += 1
                seen_at_since.update(r["id"] for r in records if r["updated_at"] == since)
            yield fresh, since
            if len(records) < PER_PAGE:
                return

    async def _read(
        self, ctx: GitHubContext, repository: str, path: str = "", **params: Any
    ) -> httpx.Response:
        """GET something of a repository. Any refusal means the token cannot read it."""
        response = await self._request(
            ctx, "GET", f"/repos/{repository}{path}", params=params, allow=(403, 404)
        )
        if response.status_code != 200:
            raise _unreadable(repository)
        return response

    async def _request(
        self, ctx: GitHubContext, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        try:
            return await ctx.request(
                method, f"{ctx.config.api_url}{path}", headers=_headers(ctx), **kwargs
            )
        except AuthenticationError:
            raise AuthenticationError(
                "GitHub rejected the access token: it is wrong, expired or revoked.",
                fix="Create a new token on GitHub and save it in the connection secrets.",
            ) from None


def _headers(ctx: GitHubContext) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {ctx.secrets.access_token.get_secret_value()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _start(config: GitHubConfig) -> str | None:
    return f"{config.start_date.isoformat()}T00:00:00Z" if config.start_date else None


def _unreadable(name: str) -> PermissionLostError:
    return PermissionLostError(
        f"The token cannot read the repository {name}.",
        fix=(
            "Check that the repository still exists under this name and that the token has "
            "access to it, or remove it from the connection."
        ),
    )


def _count(listing: httpx.Response) -> int:
    """Size of a listing requested one record per page: the number of its last page."""
    last = listing.links.get("last", {}).get("url")
    if last is None:
        return len(listing.json())
    return int(parse_qs(urlsplit(last).query)["page"][0])
