"""The Slack connector."""

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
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
    WebhookResponse,
    WebhookResult,
    action,
)

from .actions import PostedMessage, PostMessageInput, plain_text, replied
from .api import (
    INVITE_FIX,
    PAGE_SIZE,
    SlackContext,
    call,
    missing_scopes_error,
    pages,
    send,
)
from .config import SlackConfig, SlackSecrets
from .mapping import (
    Channel,
    Renderer,
    channel_item_id,
    day_item_id,
    day_of,
    has_replies,
    is_content,
    is_top_level,
    moment,
    people,
    permalink,
    slack_ts,
    thread_item_id,
    thread_signature,
)
from .version import __version__
from .webhook import Change, parse_event, url_verification_challenge, verify

#: Threads read before saving which ones were.
THREADS_BATCH = 10
#: How far back every sync reads again, to pick up edits, deletions and late replies.
OVERLAP = timedelta(days=7)
#: Longest stretch of history read before saving the position.
WINDOW = timedelta(days=30)
#: Pages of messages a webhook may read to rebuild a day; a busier day waits for the sync.
WEBHOOK_PAGES = 5
#: Pages of messages sampled per channel to estimate its size.
ESTIMATE_PAGES = 3

READ_SCOPES = {"channels:read", "channels:history", "users:read"}
PRIVATE_SCOPES = {"groups:read", "groups:history"}


def utcnow() -> datetime:
    return datetime.now(UTC)


class SlackConnector(Connector[SlackConfig, SlackSecrets]):
    manifest = Manifest(
        key="slack",
        name="Slack",
        description="Imports the conversations of Slack channels as readable threads and days.",
        version=__version__,
        config_model=SlackConfig,
        secrets_model=SlackSecrets,
        capabilities={
            Capability.PULL,
            Capability.WEBHOOK,
            Capability.ACTIONS,
            Capability.DISCOVERY,
        },
        discovery_field="channels",
    )

    async def check(self, ctx: SlackContext) -> CheckResult:
        data, headers = await send(ctx, "auth.test")
        scopes = _scopes(headers.get("x-oauth-scopes"))
        if scopes is not None and READ_SCOPES - scopes:
            error = missing_scopes_error(READ_SCOPES - scopes)
            return CheckResult.failure(error.message, fix=error.fix)
        who = f"Connected to {data.get('team', 'Slack')} as {data.get('user', 'the app')}."
        for channel_id in ctx.config.channels:
            try:
                await self._channel(ctx, channel_id)
            except PermissionLostError as error:
                fix = error.fix
                if scopes is not None and PRIVATE_SCOPES - scopes:
                    fix += (
                        " If it is a private channel, the app also needs the permissions "
                        + " and ".join(sorted(PRIVATE_SCOPES))
                        + "."
                    )
                return CheckResult.failure(error.message, fix=fix)
        count = len(ctx.config.channels)
        notes = [
            "Choose the channels to import."
            if not count
            else f"{count} channel{'' if count == 1 else 's'} can be read."
        ]
        if scopes is not None and PRIVATE_SCOPES - scopes:
            notes.append(
                "To import private channels, also add the permissions "
                + " and ".join(sorted(PRIVATE_SCOPES))
                + "."
            )
        if scopes is not None and "chat:write" not in scopes:
            notes.append("To let Syna post messages, add the permission chat:write.")
        if ctx.secrets.signing_secret is None:
            notes.append("Save the signing secret to receive new messages in real time.")
        return CheckResult.success(" ".join([who, *notes]))

    async def discover(self, ctx: SlackContext) -> list[Resource]:
        data, headers = await send(ctx, "auth.test")
        workspace = _workspace_url(data)
        scopes = _scopes(headers.get("x-oauth-scopes"))
        private = scopes is None or "groups:read" in scopes
        params = {
            "types": "public_channel,private_channel" if private else "public_channel",
            "exclude_archived": "true",
            "limit": PAGE_SIZE,
        }
        found = []
        async for page in pages(ctx, "conversations.list", params):
            for channel in page["channels"]:
                notes = [_members(channel.get("num_members", 0))]
                if channel.get("is_private"):
                    notes.append(
                        "private"
                        if ctx.config.import_restricted
                        else "private, left out unless private channels are imported"
                    )
                else:
                    notes.append("public")
                if not channel.get("is_member"):
                    notes.append("the app must be added to it first")
                found.append(
                    Resource(
                        id=channel["id"],
                        name=f"#{channel['name']}",
                        description=", ".join(notes),
                        url=f"{workspace}/archives/{channel['id']}",
                    )
                )
        return sorted(found, key=lambda resource: resource.name)

    async def estimate(self, ctx: SlackContext) -> Estimate:
        now = utcnow().timestamp()
        total, skipped, approximate = 0.0, 0, False
        for channel_id in ctx.config.channels:
            channel = await self._channel(ctx, channel_id)
            if channel.private and not ctx.config.import_restricted:
                skipped += 1
                continue
            first = _start(ctx.config, channel).timestamp()
            params = {
                "channel": channel.id,
                "oldest": f"{first:.6f}",
                "limit": PAGE_SIZE,
            }
            sample: list[dict[str, Any]] = []
            more = False
            read = 0
            async for page in pages(ctx, "conversations.history", params, channel=_label(channel)):
                sample += page.get("messages", [])
                more = bool(page.get("has_more"))
                read += 1
                if read >= ESTIMATE_PAGES:
                    break
            top = [message for message in sample if is_top_level(message)]
            count = len(
                {
                    day_of(message["ts"])
                    for message in top
                    if is_content(message) and not has_replies(message)
                }
            ) + sum(has_replies(message) for message in top)
            if more and sample:
                # Only the newest messages were read: scale to the age of the channel.
                seen = now - min(float(message["ts"]) for message in sample)
                count = count * max(now - first, seen) / max(seen, 1.0)
                approximate = True
            total += count
        notes = []
        if approximate:
            notes.append("Estimated from the most recent activity of each channel.")
        if skipped:
            notes.append(
                f"{skipped} private channel{'' if skipped == 1 else 's'} left out by the settings."
            )
        return Estimate(items=round(total), note=" ".join(notes) or None)

    async def pull(self, ctx: SlackContext) -> AsyncIterator[Event]:
        cursor: dict[str, Any] = {"channels": dict(ctx.cursor.get("channels", {}))}
        for channel_id in list(cursor["channels"]):
            if channel_id not in ctx.config.channels:
                # A channel taken out of the connection takes its content with it.
                del cursor["channels"][channel_id]
                yield ItemDelete(channel_item_id(channel_id))
        workspace = await self._workspace(ctx)
        users: dict[str, str] = {}
        unreadable: list[PermissionLostError] = []
        for channel_id in ctx.config.channels:
            try:
                async for event in self._pull_channel(ctx, workspace, channel_id, cursor, users):
                    yield event
            except PermissionLostError as error:
                # The other channels are still synchronized; the error is raised last.
                unreadable.append(error)
        yield Checkpoint(cursor)
        if unreadable:
            raise unreadable[0]

    async def _pull_channel(
        self,
        ctx: SlackContext,
        workspace: str,
        channel_id: str,
        cursor: dict[str, Any],
        users: dict[str, str],
    ) -> AsyncIterator[Event]:
        channel = await self._channel(ctx, channel_id)
        states: dict[str, dict[str, Any]] = cursor["channels"]
        if channel.private and not ctx.config.import_restricted:
            if channel_id in states:
                # It was public when imported: nothing of it may stay.
                del states[channel_id]
                yield ItemDelete(channel_item_id(channel_id))
                yield Checkpoint(cursor)
            return
        state = dict(states.get(channel_id, {}))
        if (
            state.get("name", channel.name) != channel.name
            or state.get("private", channel.private) != channel.private
        ):
            # Titles carry the name, and the private mark goes on every item: read it all again.
            state = {}
        state.update(name=channel.name, private=channel.private)
        states[channel_id] = state
        threads: dict[str, str] = state.setdefault("threads", {})
        days = set(state.get("days", []))

        floor = _start(ctx.config, channel)
        if "until" in state:
            floor = max(floor, moment(state["until"]) - OVERLAP)
        start = datetime.combine(floor.date(), time.min, UTC)
        now = utcnow()
        while start < now:
            end = min(start + WINDOW, now)
            async for event in self._pull_window(
                ctx, workspace, channel, users, (start, end), threads, days, cursor
            ):
                yield event
            # Only what the next sync reads again is worth remembering.
            keep_from = end - OVERLAP
            for thread_ts in [ts for ts in threads if float(ts) < keep_from.timestamp()]:
                del threads[thread_ts]
            days = {d for d in days if date.fromisoformat(d) >= keep_from.date()}
            state["days"] = sorted(days)
            state["until"] = slack_ts(end)
            yield Checkpoint(cursor)
            start = end

    async def _pull_window(
        self,
        ctx: SlackContext,
        workspace: str,
        channel: Channel,
        users: dict[str, str],
        span: tuple[datetime, datetime],
        threads: dict[str, str],
        days: set[str],
        cursor: dict[str, Any],
    ) -> AsyncIterator[Event]:
        """The items of a stretch of whole days, from the messages Slack holds now."""
        start, end = span
        messages = await self._history(ctx, channel, start, end, patient=True) or []
        top = [message for message in messages if is_top_level(message)]
        renderer = Renderer(workspace, channel, users)
        read = 0
        for root in (message for message in top if has_replies(message)):
            signature = thread_signature(root)
            if threads.get(root["ts"]) == signature:
                continue  # Nothing was added, removed or edited since it was read.
            try:
                thread = await self._replies(ctx, channel, root["ts"], patient=True)
                if thread is None:
                    continue
                await self._names(ctx, users, thread)
            except RateLimitedError:
                # Each thread takes a request: the ones read so far are not read again.
                yield Checkpoint(cursor)
                raise
            item = renderer.thread_item(thread)
            yield ItemUpsert(item) if item else ItemDelete(thread_item_id(channel.id, root["ts"]))
            threads[root["ts"]] = signature
            read += 1
            if read % THREADS_BATCH == 0:
                yield Checkpoint(cursor)
        plain = [message for message in top if not has_replies(message)]
        for message in plain:
            if threads.pop(message["ts"], None) is not None:
                # It was a thread and lost its last reply: only a message remains.
                yield ItemDelete(thread_item_id(channel.id, message["ts"]))
        await self._names(ctx, users, plain)

        day = start.date()
        while day < end.date() or (day == end.date() and end.time() != time.min):
            item = renderer.day_item(day, [m for m in plain if day_of(m["ts"]) == day])
            if item:
                days.add(day.isoformat())
                yield ItemUpsert(item)
            elif day.isoformat() in days:
                # Imported before, and nothing is left of it.
                days.discard(day.isoformat())
                yield ItemDelete(day_item_id(channel.id, day))
            day += timedelta(days=1)

    async def handle_webhook(self, ctx: SlackContext, request: WebhookRequest) -> WebhookResult:
        secret = ctx.secrets.signing_secret
        verify(request, secret.get_secret_value() if secret else "")
        payload = request.json()
        if not isinstance(payload, dict):
            raise WebhookRejectedError(
                "The request does not look like a Slack event.", status_code=400
            )
        challenge = url_verification_challenge(request)
        if challenge is not None:
            # Slack checks the address once, when it is saved, and expects the challenge back.
            return WebhookResult(response=WebhookResponse(body=challenge))
        if payload.get("type") != "event_callback":
            # Notices such as app_rate_limited.
            return WebhookResult()
        try:
            delivery_id = str(payload["event_id"])
            change = parse_event(payload["event"])
        except (KeyError, TypeError, AttributeError) as exc:
            raise WebhookRejectedError(
                "The request does not look like a Slack event.", status_code=400
            ) from exc
        events = await self._webhook_events(ctx, change) if change else []
        return WebhookResult(events=events, delivery_id=delivery_id)

    async def _webhook_events(self, ctx: SlackContext, change: Change) -> list[ItemEvent]:
        """Events of an authenticated delivery. Whatever is out of scope yields nothing."""
        if change.channel not in ctx.config.channels:
            return []
        keep_private = ctx.config.import_restricted
        if change.kind == "deleted":
            return [ItemDelete(channel_item_id(change.channel))]
        if change.kind == "private":
            # With private channels imported, the next sync reads it again with the mark.
            return [] if keep_private else [ItemDelete(channel_item_id(change.channel))]
        if change.private and not keep_private:
            return _forget(change)
        workspace = await self._workspace(ctx)
        try:
            channel = await self._channel(ctx, change.channel)
        except PermissionLostError as error:
            ctx.logger.info("Event ignored: %s", error.message)
            return []
        if channel.private and not keep_private:
            return _forget(change)
        users: dict[str, str] = {}
        if change.kind == "day":
            return await self._refresh_day(ctx, workspace, channel, users, day_of(change.ts))
        return await self._refresh_thread(ctx, workspace, channel, users, change.ts)

    async def _refresh_thread(
        self,
        ctx: SlackContext,
        workspace: str,
        channel: Channel,
        users: dict[str, str],
        thread_ts: str,
    ) -> list[ItemEvent]:
        messages = await self._replies(ctx, channel, thread_ts)
        if messages is None:
            return [ItemDelete(thread_item_id(channel.id, thread_ts))]
        await self._names(ctx, users, messages)
        item = Renderer(workspace, channel, users).thread_item(messages)
        if item is None:
            # Its replies are gone: the first message is an ordinary message again.
            events: list[ItemEvent] = [ItemDelete(thread_item_id(channel.id, thread_ts))]
            return events + await self._refresh_day(
                ctx, workspace, channel, users, day_of(thread_ts)
            )
        events = [ItemUpsert(item)]
        if len(messages) == 2:
            # It has just become a thread: its first message leaves the item of its day.
            events += await self._refresh_day(ctx, workspace, channel, users, day_of(thread_ts))
        return events

    async def _refresh_day(
        self,
        ctx: SlackContext,
        workspace: str,
        channel: Channel,
        users: dict[str, str],
        day: date,
    ) -> list[ItemEvent]:
        start = datetime.combine(day, time.min, UTC)
        messages = await self._history(
            ctx, channel, start, start + timedelta(days=1), max_pages=WEBHOOK_PAGES
        )
        if messages is None:
            ctx.logger.info("A very busy day is left to the next sync: %s", day.isoformat())
            return []
        plain = [m for m in messages if is_top_level(m) and not has_replies(m)]
        await self._names(ctx, users, plain)
        item = Renderer(workspace, channel, users).day_item(day, plain)
        return [ItemUpsert(item)] if item else [ItemDelete(day_item_id(channel.id, day))]

    @action(
        description="Post a message to a channel of the connection, or in one of its threads.",
        target=replied,
    )
    async def post_message(self, ctx: SlackContext, input: PostMessageInput) -> PostedMessage:
        channel_id = await self._resolve(ctx, input.channel)
        body: dict[str, Any] = {"channel": channel_id, "text": plain_text(input.text)}
        if input.thread_ts:
            body["thread_ts"] = input.thread_ts
        workspace = await self._workspace(ctx)
        data = await call(ctx, "chat.postMessage", body=body, channel=input.channel)
        ts = data["ts"]
        return PostedMessage(
            channel=channel_id, ts=ts, url=permalink(workspace, channel_id, ts, input.thread_ts)
        )

    async def _resolve(self, ctx: SlackContext, value: str) -> str:
        """Id of a channel of the connection, given as an id or as a name."""
        value = value.strip()
        wanted = value.removeprefix("#").lower()
        if value.upper() in ctx.config.channels:
            return value.upper()
        for channel_id in ctx.config.channels:
            channel = await self._channel(ctx, channel_id)
            if channel.name == wanted:
                return channel.id
        raise InvalidConfigurationError(
            f"{value} is not one of the channels of this connection.",
            fix="Add the channel to the connection first, or use the name or id of one of its own.",
        )

    async def _workspace(self, ctx: SlackContext) -> str:
        """Address of the Slack workspace, the base of every link to a message."""
        return _workspace_url(await call(ctx, "auth.test"))

    async def _channel(self, ctx: SlackContext, channel_id: str) -> Channel:
        data = await call(
            ctx,
            "conversations.info",
            {"channel": channel_id, "include_num_members": "true"},
            channel=channel_id,
        )
        info = data["channel"]
        if info.get("is_im") or info.get("is_mpim"):
            raise InvalidConfigurationError(
                f"{channel_id} is a direct message, which is never imported.",
                fix="Remove it from the channels of the connection.",
            )
        channel = Channel(
            id=info["id"],
            name=info.get("name") or info["id"],
            private=bool(info.get("is_private")),
            created=moment(info.get("created", 0)),
            members=info.get("num_members", 0),
            is_member=bool(info.get("is_member")),
        )
        if not channel.is_member:
            raise PermissionLostError(
                f"The bot is not a member of {_label(channel)}.", fix=INVITE_FIX
            )
        return channel

    async def _history(
        self,
        ctx: SlackContext,
        channel: Channel,
        start: datetime,
        end: datetime,
        *,
        max_pages: int | None = None,
        patient: bool = False,
    ) -> list[dict[str, Any]] | None:
        """Top-level messages sent from ``start`` up to ``end``, oldest first.

        ``None`` when there are more than ``max_pages`` pages of them.
        """
        params = {
            "channel": channel.id,
            "oldest": slack_ts(start),
            "latest": slack_ts(end),
            "inclusive": "true",
            "limit": PAGE_SIZE,
        }
        found: dict[str, dict[str, Any]] = {}
        count = 0
        async for page in pages(
            ctx, "conversations.history", params, channel=_label(channel), patient=patient
        ):
            count += 1
            for message in page.get("messages", []):
                # Slack includes both ends of the range.
                if start.timestamp() <= float(message["ts"]) < end.timestamp():
                    found[message["ts"]] = message
            if max_pages and count >= max_pages and page.get("has_more"):
                return None
        return sorted(found.values(), key=lambda message: float(message["ts"]))

    async def _replies(
        self, ctx: SlackContext, channel: Channel, thread_ts: str, *, patient: bool = False
    ) -> list[dict[str, Any]] | None:
        """A thread, first message included, oldest first; ``None`` when it no longer exists."""
        params = {"channel": channel.id, "ts": thread_ts, "limit": PAGE_SIZE}
        found: dict[str, dict[str, Any]] = {}
        async for page in pages(
            ctx,
            "conversations.replies",
            params,
            channel=_label(channel),
            allow=("thread_not_found",),
            patient=patient,
        ):
            if not page.get("ok"):
                return None
            found.update((message["ts"], message) for message in page["messages"])
        return sorted(found.values(), key=lambda message: float(message["ts"]))

    async def _names(
        self, ctx: SlackContext, users: dict[str, str], messages: list[Mapping[str, Any]]
    ) -> None:
        """Read the display names of the people in ``messages`` that are not known yet."""
        for user_id in sorted(people(messages) - users.keys()):
            data = await call(ctx, "users.info", {"user": user_id}, allow=("user_not_found",))
            profile = (data.get("user") or {}).get("profile") or {}
            users[user_id] = (
                profile.get("display_name")
                or profile.get("real_name")
                or (data.get("user") or {}).get("real_name")
                or (data.get("user") or {}).get("name")
                or ""
            )


def _forget(change: Change) -> list[ItemEvent]:
    """Remove what an event of a channel that must not be imported would have updated."""
    if change.kind == "thread":
        return [
            ItemDelete(thread_item_id(change.channel, change.ts)),
            ItemDelete(day_item_id(change.channel, day_of(change.ts))),
        ]
    return [ItemDelete(day_item_id(change.channel, day_of(change.ts)))]


def _start(config: SlackConfig, channel: Channel) -> datetime:
    """Where the history of a channel starts: its creation, or the date chosen by the admin."""
    if config.start_date:
        return max(channel.created, datetime.combine(config.start_date, time.min, UTC))
    return channel.created


def _label(channel: Channel) -> str:
    return f"#{channel.name}"


def _scopes(header: str | None) -> set[str] | None:
    """Permissions of the token, from the header Slack adds to every answer."""
    if header is None:
        return None
    return {scope.strip() for scope in header.split(",") if scope.strip()}


def _workspace_url(data: Mapping[str, Any]) -> str:
    return str(data["url"]).rstrip("/")


def _members(count: int) -> str:
    return f"{count} member{'' if count == 1 else 's'}"
