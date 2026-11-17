"""The Confluence Cloud connector."""

import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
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
    secrets_equal,
    verify_hmac_sha256,
)

from .actions import (
    AddCommentInput,
    AddedComment,
    CreatedPage,
    CreatePageInput,
    commented,
    parent_page,
    text_to_storage,
)
from .config import ConfluenceConfig, ConfluenceSecrets
from .mapping import (
    COMMENT_EXPAND,
    INFO_EXPAND,
    KINDS,
    PAGE_EXPAND,
    comment_external_id,
    comment_item,
    content_external_id,
    content_item,
    has_restrictions,
    is_restricted,
    page_url,
)
from .storage import account_ids
from .version import __version__
from .webhook import Delivery, parse_delivery

API = "/wiki/rest/api"
V2 = "/wiki/api/v2"
#: With the body expanded, Confluence returns 50 results at most.
PAGE_LIMIT = 50
#: Search indexes content a little after it is saved, and compares dates by the minute: a
#: sync starts this far before the newest change it has seen. Reading twice is harmless.
OVERLAP = timedelta(minutes=10)

type ConfluenceContext = Context[ConfluenceConfig, ConfluenceSecrets]


@dataclass
class _Info:
    """What the connector knows of a page, to decide about it and about its comments."""

    id: str
    kind: str
    status: str
    space: str
    title: str
    address: str
    restricted: bool


@dataclass
class _Run:
    """Lookups shared by the requests of one operation."""

    zone: tzinfo = UTC
    names: dict[str, str] = field(default_factory=dict)
    pages: dict[str, _Info | None] = field(default_factory=dict)
    ancestors: dict[str, bool] = field(default_factory=dict)


class ConfluenceConnector(Connector[ConfluenceConfig, ConfluenceSecrets]):
    manifest = Manifest(
        key="confluence",
        name="Confluence",
        description="Imports pages, blog posts and comments from Confluence Cloud spaces.",
        version=__version__,
        config_model=ConfluenceConfig,
        secrets_model=ConfluenceSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="spaces",
    )

    async def check(self, ctx: ConfluenceContext) -> CheckResult:
        me = await self._request(ctx, "GET", f"{API}/user/current", allow=(403, 404))
        if me.status_code == 404:
            return CheckResult.failure(
                f"There is no Confluence site at {ctx.config.site_url}.",
                fix="Copy the address from your browser, up to atlassian.net.",
            )
        if me.status_code == 403:
            return CheckResult.failure(
                "The account is not allowed to use Confluence on this site.",
                fix="Ask a site administrator to give the account access to Confluence.",
            )
        who = f"Connected as {me.json().get('displayName') or 'the account'}."
        keys = ctx.config.spaces
        if not keys:
            return CheckResult.success(f"{who} Choose the spaces to import.")
        found = await self._spaces(ctx, keys)
        missing = [key for key in keys if key.casefold() not in found]
        if missing:
            names = ", ".join(missing)
            return CheckResult.failure(
                f"The account cannot see {'the space' if len(missing) == 1 else 'the spaces'} "
                f"{names}.",
                fix=(
                    "Check the key (it is in the address of the space), and give the account the "
                    "View permission on the space in Confluence, or remove it from the connection."
                ),
            )
        count = "1 space" if len(keys) == 1 else f"{len(keys)} spaces"
        return CheckResult.success(f"{who} {count} can be read.")

    async def discover(self, ctx: ConfluenceContext) -> list[Resource]:
        site = ctx.config.site_url
        resources = []
        url: str | None = f"{V2}/spaces"
        params: dict[str, Any] | None = {"limit": 250, "sort": "name", "status": "current"}
        while url:
            page = (await self._request(ctx, "GET", url, params=params)).json()
            resources.extend(
                Resource(
                    id=space["key"],
                    name=f"{space['name']} ({space['key']})",
                    url=f"{site}/wiki{space['_links']['webui']}"
                    if (space.get("_links") or {}).get("webui")
                    else None,
                )
                for space in page.get("results") or []
                # People rarely want to import somebody's personal space, and a large site has
                # hundreds: they can still type the key.
                if space.get("type") not in ("personal", "system")
            )
            url, params = _next_url(ctx, page), None
        return resources

    async def estimate(self, ctx: ConfluenceContext) -> Estimate:
        total = 0
        kinds = "type in (page, blogpost)" if ctx.config.blog_posts else "type = page"
        for key in ctx.config.spaces:
            cql = f'space = "{key}" AND {kinds}'
            if ctx.config.start_date:
                cql += f' AND lastmodified >= "{ctx.config.start_date.isoformat()}"'
            counted = await self._request(
                ctx, "GET", f"{API}/search", params={"cql": cql, "limit": 1}, allow=(400,)
            )
            # An unknown or hidden space makes the query invalid.
            if counted.status_code == 400:
                raise _unreadable(key)
            total += counted.json()["totalSize"]
        note = "Comments are not counted." if ctx.config.comments else None
        return Estimate(items=total, note=note)

    # Sync ---------------------------------------------------------------------------------

    async def pull(self, ctx: ConfluenceContext) -> AsyncIterator[Event]:
        if not ctx.config.spaces:
            return
        run = _Run(zone=await self._zone(ctx))
        cursor: dict[str, Any] = {
            "spaces": {key: dict(state) for key, state in ctx.cursor.get("spaces", {}).items()}
        }
        unreadable: list[PermissionLostError] = []
        for key in ctx.config.spaces:
            try:
                async for event in self._pull_space(ctx, run, key, cursor):
                    yield event
            except PermissionLostError as error:
                # The other spaces are still synchronized; the error is raised last.
                unreadable.append(error)
        if unreadable:
            raise unreadable[0]

    async def _pull_space(
        self, ctx: ConfluenceContext, run: _Run, key: str, cursor: dict[str, Any]
    ) -> AsyncIterator[Event]:
        state = cursor["spaces"].setdefault(key, {})
        if "content" in state:
            # Trashed pages cannot be searched: they are listed apart. A full sync needs no
            # such pass, since what it does not read is removed.
            for content_id in await self._trashed(ctx, key):
                yield ItemDelete(content_id)
        kinds = "type in (page, blogpost)" if ctx.config.blog_posts else "type = page"
        async for event in self._stream(
            ctx, run, key, state, cursor, "content", kinds, PAGE_EXPAND, self._content_events
        ):
            yield event
        if ctx.config.comments:
            async for event in self._stream(
                ctx, run, key, state, cursor, "comments", "type = comment", COMMENT_EXPAND,
                self._comment_events,
            ):  # fmt: skip
                yield event

    async def _stream(
        self,
        ctx: ConfluenceContext,
        run: _Run,
        key: str,
        state: dict[str, Any],
        cursor: dict[str, Any],
        name: str,
        kinds: str,
        expand: str,
        handle: Any,
    ) -> AsyncIterator[Event]:
        """One search over the content of a space, oldest change first, one checkpoint a page."""
        since = _parse(state[name]) if name in state else None
        clauses = [f'space = "{key}"', kinds, _since(ctx.config, since, run.zone)]
        cql = " AND ".join(clause for clause in clauses if clause)
        url: str | None = f"{API}/content/search"
        params: dict[str, Any] | None = {
            "cql": f"{cql} ORDER BY lastmodified ASC",
            "expand": expand,
            "limit": PAGE_LIMIT,
        }
        while url:
            response = await self._request(ctx, "GET", url, params=params, allow=(400,))
            if response.status_code == 400:
                raise _unreadable(key)
            page = response.json()
            results = page.get("results") or []
            for data in results:
                for event in await handle(ctx, run, data):
                    yield event
            if results:
                state[name] = _format(_parse(results[-1]["version"]["when"]))
            yield Checkpoint(cursor)
            url, params = (_next_url(ctx, page) if results else None), None

    async def _trashed(self, ctx: ConfluenceContext, key: str) -> list[str]:
        """Identifiers of the pages and blog posts of a space that are in the trash."""
        space = (await self._spaces(ctx, [key])).get(key.casefold())
        if space is None:
            raise _unreadable(key)
        kinds = ("pages", "blogposts") if ctx.config.blog_posts else ("pages",)
        trashed = []
        for kind in kinds:
            url: str | None = f"{V2}/spaces/{space['id']}/{kind}"
            params: dict[str, Any] | None = {"status": "trashed", "limit": 250}
            while url:
                page = (await self._request(ctx, "GET", url, params=params)).json()
                trashed.extend(content_external_id(entry["id"]) for entry in page["results"])
                url, params = _next_url(ctx, page), None
        return trashed

    async def _content_events(
        self, ctx: ConfluenceContext, run: _Run, data: dict[str, Any]
    ) -> list[ItemEvent]:
        """Events of a page or blog post read with ``PAGE_EXPAND``."""
        if data.get("type") not in KINDS or (
            data["type"] == "blogpost" and not ctx.config.blog_posts
        ):
            return []
        content_id = content_external_id(data["id"])
        info = await self._inspect(ctx, run, data)
        run.pages[info.id] = info
        if info.status != "current" or info.space.casefold() not in _scope(ctx):
            # Trashed, archived, or moved to a space outside the connection.
            return [ItemDelete(content_id)]
        if info.restricted and not ctx.config.import_restricted:
            # Its comments go with it.
            return [ItemDelete(content_id)]
        storage = ((data.get("body") or {}).get("storage") or {}).get("value", "")
        names = await self._names(ctx, run, account_ids(storage))
        return [
            ItemUpsert(content_item(ctx.config.site_url, data, names, info.restricted)),
        ]

    async def _comment_events(
        self, ctx: ConfluenceContext, run: _Run, data: dict[str, Any]
    ) -> list[ItemEvent]:
        """Events of a comment read with ``COMMENT_EXPAND``."""
        comment_id = comment_external_id(data["id"])
        container = data.get("container") or {}
        if container.get("type") not in KINDS or (
            container["type"] == "blogpost" and not ctx.config.blog_posts
        ):
            return []
        info = await self._info(ctx, run, str(container["id"]))
        if (
            info is None
            or info.status != "current"
            or data.get("status", "current") != "current"
            or info.space.casefold() not in _scope(ctx)
            # A comment of a restricted page is restricted too.
            or (info.restricted and not ctx.config.import_restricted)
        ):
            return [ItemDelete(comment_id)]
        storage = ((data.get("body") or {}).get("storage") or {}).get("value", "")
        names = await self._names(ctx, run, account_ids(storage))
        return [
            ItemUpsert(
                comment_item(
                    ctx.config.site_url,
                    data,
                    info.id,
                    info.title,
                    info.address,
                    info.space,
                    names,
                    info.restricted,
                )
            )
        ]

    # Lookups ------------------------------------------------------------------------------

    async def _zone(self, ctx: ConfluenceContext) -> tzinfo:
        """Time zone of the account, in which CQL reads dates."""
        me = (await self._request(ctx, "GET", f"{API}/user/current")).json()
        try:
            return ZoneInfo(me["timeZone"]) if me.get("timeZone") else UTC
        except (ZoneInfoNotFoundError, ValueError):
            return UTC

    async def _spaces(self, ctx: ConfluenceContext, keys: list[str]) -> dict[str, dict[str, Any]]:
        """The spaces the account can see among ``keys``, by lower case key."""
        response = await self._request(
            ctx, "GET", f"{V2}/spaces", params={"keys": ",".join(keys), "limit": 250}
        )
        return {space["key"].casefold(): space for space in response.json()["results"]}

    async def _inspect(self, ctx: ConfluenceContext, run: _Run, data: dict[str, Any]) -> _Info:
        restricted = is_restricted(data)
        for ancestor in data.get("ancestors") or []:
            if restricted:
                break
            # Folders and other containers have no restrictions API: only pages are checked.
            if ancestor.get("type") == "page":
                restricted = await self._ancestor_restricted(ctx, run, str(ancestor["id"]))
        return _Info(
            id=str(data["id"]),
            kind=data["type"],
            status=data.get("status") or "current",
            space=(data.get("space") or {}).get("key") or "",
            title=data.get("title") or "",
            address=page_url(ctx.config.site_url, data),
            restricted=restricted,
        )

    async def _ancestor_restricted(self, ctx: ConfluenceContext, run: _Run, page_id: str) -> bool:
        """Whether an ancestor limits who can view it: its descendants inherit the limit."""
        if page_id not in run.ancestors:
            response = await self._request(
                ctx, "GET", f"{API}/content/{page_id}/restriction/byOperation/read", allow=(404,)
            )
            # An ancestor the account cannot read is surely restricted.
            run.ancestors[page_id] = response.status_code == 404 or has_restrictions(
                response.json().get("restrictions")
            )
        return run.ancestors[page_id]

    async def _info(self, ctx: ConfluenceContext, run: _Run, page_id: str) -> _Info | None:
        """A page already seen in this operation, or read now. None when it is gone."""
        if page_id not in run.pages:
            response = await self._request(
                ctx, "GET", f"{API}/content/{page_id}", params={"expand": INFO_EXPAND}, allow=(404,)
            )
            run.pages[page_id] = (
                None
                if response.status_code == 404
                else await self._inspect(ctx, run, response.json())
            )
        return run.pages[page_id]

    async def _names(self, ctx: ConfluenceContext, run: _Run, accounts: set[str]) -> dict[str, str]:
        """Display names of the accounts a text mentions, for the mentions in it."""
        wanted = sorted(accounts - run.names.keys())
        for start in range(0, len(wanted), 100):
            chunk = wanted[start : start + 100]
            response = await self._request(
                ctx,
                "GET",
                f"{API}/user/bulk",
                params=[("accountId", account) for account in chunk],
                allow=(400, 404),
            )
            users = response.json().get("results", []) if response.status_code == 200 else []
            found = {user["accountId"]: user.get("displayName") or "" for user in users}
            # Unknown accounts are remembered as nameless: they are not asked for again.
            run.names.update({account: found.get(account, "") for account in chunk})
        return run.names

    # Webhooks -----------------------------------------------------------------------------

    async def handle_webhook(
        self, ctx: ConfluenceContext, request: WebhookRequest
    ) -> WebhookResult:
        secret = ctx.secrets.webhook_secret
        if secret is None:
            raise WebhookRejectedError(
                "This connection has no webhook secret, so incoming events cannot be trusted.",
                fix="Save in the connection the secret that the sender of the events uses.",
            )
        if not _authentic(request, secret.get_secret_value()):
            raise WebhookRejectedError(
                "The request does not carry the webhook secret: its signature or its "
                "secret header is missing or does not match.",
                fix="Check that the sender uses the secret saved in the connection.",
            )
        try:
            delivery = parse_delivery(request.json(), request.query.get("event"))
        except (KeyError, TypeError, AttributeError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a Confluence event.", status_code=400
            ) from exc
        # Unique per delivery and kept on retries, as replay protection needs.
        delivery_id = request.header("X-Atlassian-Webhook-Identifier")
        if delivery is None:
            return WebhookResult(delivery_id=delivery_id)
        if not delivery_id and delivery.timestamp:
            delivery_id = f"{delivery.event}:{delivery.content_id}:{delivery.timestamp}"
        if not delivery_id:
            raise WebhookRejectedError(
                "The request has no X-Atlassian-Webhook-Identifier header and no timestamp, "
                "so a replay could not be recognised.",
                fix="Make the sender add a header that differs for every delivery.",
                status_code=400,
            )
        events = await self._webhook_events(ctx, delivery)
        return WebhookResult(events=events, delivery_id=delivery_id)

    async def _webhook_events(self, ctx: ConfluenceContext, delivery: Delivery) -> list[ItemEvent]:
        """Events of an authenticated delivery. Whatever is out of scope yields nothing."""
        run = _Run()
        if delivery.kind == "comment":
            comment_id = comment_external_id(delivery.content_id)
            if delivery.gone:
                return [ItemDelete(comment_id)]
            if not ctx.config.comments:
                return []
            data = await self._content(ctx, delivery.content_id, COMMENT_EXPAND)
            if data is None:
                return [ItemDelete(comment_id)]
            return await self._comment_events(ctx, run, data)

        content_id = content_external_id(delivery.content_id)
        if delivery.kind == "blogpost" and not ctx.config.blog_posts:
            return []
        if delivery.gone:
            return [ItemDelete(content_id)]
        if delivery.space and delivery.space.casefold() not in _scope(ctx):
            # An update that names a space outside the connection may be a move out of it.
            return [ItemDelete(content_id)] if delivery.action == "updated" else []
        data = await self._content(ctx, delivery.content_id, PAGE_EXPAND)
        if data is None:
            return [ItemDelete(content_id)]
        return await self._content_events(ctx, run, data)

    async def _content(
        self, ctx: ConfluenceContext, content_id: str, expand: str
    ) -> dict[str, Any] | None:
        """A page or comment with ``expand``, or None when it is gone or hidden from the account."""
        response = await self._request(
            ctx,
            "GET",
            f"{API}/content/{content_id}",
            params={"expand": expand},
            allow=(403, 404),
        )
        return None if response.status_code in (403, 404) else response.json()

    # Actions ------------------------------------------------------------------------------

    @action(description="Create a page in one of the spaces of the connection.", target=parent_page)
    async def create_page(self, ctx: ConfluenceContext, input: CreatePageInput) -> CreatedPage:
        _in_connection(ctx, input.space)
        space = (await self._spaces(ctx, [input.space])).get(input.space.casefold())
        if space is None:
            raise _cannot_create(input.space)
        payload: dict[str, Any] = {
            "spaceId": space["id"],
            "status": "current",
            "title": input.title,
            "body": {"representation": "storage", "value": text_to_storage(input.body)},
        }
        if input.parent:
            payload["parentId"] = await self._parent(ctx, space, input.parent)
        response = await self._request(
            ctx, "POST", f"{V2}/pages", json=payload, allow=(400, 403, 404, 409)
        )
        if response.status_code in (403, 404):
            raise _cannot_create(input.space)
        if response.status_code in (400, 409):
            raise ConnectorError(
                f"Confluence did not accept the page: {_problems(response)}",
                fix="Check that no page of the space has this title and that the parent exists.",
            )
        created = response.json()
        webui = (created.get("_links") or {}).get("webui")
        site = ctx.config.site_url
        url = (
            f"{site}/wiki{webui}"
            if webui
            else f"{site}/wiki/spaces/{input.space}/pages/{created['id']}"
        )
        return CreatedPage(id=str(created["id"]), url=url)

    @action(
        description="Add a comment at the bottom of a page or blog post of the connection.",
        target=commented,
    )
    async def add_comment(self, ctx: ConfluenceContext, input: AddCommentInput) -> AddedComment:
        content = await self._content(ctx, input.page, "space")
        if content is None or content.get("type") not in KINDS:
            raise _cannot_comment(input.page)
        _in_connection(ctx, (content.get("space") or {}).get("key", ""))
        target = "pageId" if content["type"] == "page" else "blogPostId"
        response = await self._request(
            ctx,
            "POST",
            f"{V2}/footer-comments",
            json={
                target: input.page,
                "body": {"representation": "storage", "value": text_to_storage(input.body)},
            },
            allow=(400, 403, 404, 413),
        )
        if response.status_code in (403, 404):
            raise _cannot_comment(input.page)
        if response.status_code in (400, 413):
            raise ConnectorError(
                f"Confluence did not accept the comment: {_problems(response)}",
                fix="Shorten the comment, or check that the page still accepts comments.",
            )
        comment_id = str(response.json()["id"])
        address = page_url(ctx.config.site_url, content)
        return AddedComment(id=comment_id, url=f"{address}?focusedCommentId={comment_id}")

    async def _parent(self, ctx: ConfluenceContext, space: dict[str, Any], parent: str) -> str:
        """Id of the parent page, given as an id or as the title of a page of the space."""
        if parent.isdigit():
            return parent
        response = await self._request(
            ctx,
            "GET",
            f"{V2}/pages",
            params={"space-id": space["id"], "title": parent, "status": "current", "limit": 1},
        )
        results = response.json()["results"]
        if not results:
            raise ConnectorError(
                f"There is no page titled '{parent}' in the space {space['key']}.",
                fix="Use the exact title of the page, or its id.",
            )
        return str(results[0]["id"])

    # Requests -----------------------------------------------------------------------------

    async def _request(
        self, ctx: ConfluenceContext, method: str, path: str, **kwargs: Any
    ) -> httpx.Response:
        url = path if path.startswith("https://") else f"{ctx.config.site_url}{path}"
        try:
            return await ctx.request(method, url, headers=_headers(ctx), **kwargs)
        except AuthenticationError:
            raise AuthenticationError(
                "Confluence rejected the email and API token: one of them is wrong, or the "
                "token expired or was revoked.",
                fix=(
                    "Create a new API token (without scopes) for the same account at "
                    "id.atlassian.com and save it with the account email in the connection."
                ),
            ) from None


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _format(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _since(config: ConfluenceConfig, since: datetime | None, zone: tzinfo) -> str:
    """CQL bound of the content to read, written in the time zone of the account."""
    if since is not None:
        start = (since - OVERLAP).astimezone(zone)
        return f'lastmodified >= "{start.strftime("%Y-%m-%d %H:%M")}"'
    if config.start_date:
        return f'lastmodified >= "{config.start_date.isoformat()}"'
    return ""


def _scope(ctx: ConfluenceContext) -> set[str]:
    return {key.casefold() for key in ctx.config.spaces}


def _next_url(ctx: ConfluenceContext, page: dict[str, Any]) -> str | None:
    """Address of the next page of a listing. Confluence gives it relative to the site or
    to its ``/wiki`` base, depending on the API."""
    links = page.get("_links") or {}
    following = links.get("next")
    if not following:
        return None
    if following.startswith("/wiki/"):
        return f"{ctx.config.site_url}{following}"
    return f"{links.get('base') or ctx.config.site_url + '/wiki'}{following}"


def _headers(ctx: ConfluenceContext) -> dict[str, str]:
    pair = f"{ctx.secrets.email.get_secret_value()}:{ctx.secrets.api_token.get_secret_value()}"
    return {
        "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
        "Accept": "application/json",
    }


def _authentic(request: WebhookRequest, secret: str) -> bool:
    """A signed body (``X-Hub-Signature: sha256=...``) or the secret itself in a header.

    Confluence Cloud has no webhook settings of its own. Apps and relays sign what they send,
    but an automation rule can only add fixed headers, hence the second form.
    """
    signature = request.header("X-Hub-Signature") or ""
    if signature.startswith("sha256=") and verify_hmac_sha256(
        secret, request.body, signature.removeprefix("sha256=")
    ):
        return True
    return secrets_equal(secret, request.header("X-Syna-Webhook-Secret"))


def _in_connection(ctx: ConfluenceContext, space: str) -> None:
    if space.casefold() not in _scope(ctx):
        raise InvalidConfigurationError(
            f"The space {space} is not part of this connection.",
            fix="Add it to the spaces of the connection first.",
        )


def _unreadable(key: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot read the space {key}.",
        fix=(
            "Check that the space still exists with this key and that the account has the "
            "View permission on it, or remove it from the connection."
        ),
    )


def _cannot_create(space: str) -> PermissionLostError:
    return PermissionLostError(
        f"The account cannot create pages in the space {space}.",
        fix="Give the account the Add pages permission on the space in Confluence.",
    )


def _cannot_comment(page: str) -> PermissionLostError:
    return PermissionLostError(
        f"There is no page {page}, or the account cannot comment on it.",
        fix="Check the id, and give the account the Add comments permission in Confluence.",
    )


def _problems(response: httpx.Response) -> str:
    """The error messages of a Confluence answer, as one sentence."""
    try:
        body = response.json()
        entries = body.get("errors") or []
        messages = [
            entry.get("detail") or entry.get("title") or ""
            for entry in entries
            if isinstance(entry, dict)
        ] or [body.get("message") or ""]
    except (ValueError, AttributeError):
        messages = []
    return " ".join(str(m).rstrip(".") + "." for m in messages if m) or "no reason given."
