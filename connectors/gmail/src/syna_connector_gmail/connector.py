"""The Gmail connector.

The first sync lists the conversations of the selection (labels and search) and saves the
history id of the mailbox taken before it. Later syncs read the mailbox history from that
id, and fetch again only the conversations it mentions. When Gmail no longer keeps that
history, the selection is listed again.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
from syna_connector_google_common import GoogleClient
from syna_connector_sdk import (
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
    RateLimitedError,
    Resource,
    action,
)

from .actions import CreateDraftReplyInput, DraftReply, encode, replied, reply_message
from .config import GmailConfig, GmailSecrets
from .mapping import is_body, parts, thread_item, thread_url, visible_messages
from .version import __version__

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
#: Conversations, or history records, read before the position is saved. Google lets one user
#: read about 50 whole conversations a minute.
PAGE_SIZE = 25
HISTORY_PAGE_SIZE = 100
#: Ids listed at once: a listing costs the same whatever its size.
IDS_PAGE_SIZE = 500
#: The quota is per minute: a sync waits for the next one, this many times for a conversation.
QUOTA_WAIT = 60.0
QUOTA_WAITS = 3
REPLY_HEADERS = ("From", "To", "Cc", "Reply-To", "Subject", "Message-ID", "References")

LABEL_FIX = (
    "In Gmail, choose the + next to Labels in the left column, name the label exactly as in "
    "the connection, and apply it to the conversations Syna should know. To label mail "
    "automatically, search for it, open the search options, choose Create filter and tick "
    "Apply the label."
)

type GmailContext = Context[GmailConfig, GmailSecrets]


class _HistoryExpired(Exception):
    """Gmail no longer keeps the history from the saved position."""


class GmailConnector(Connector[GmailConfig, GmailSecrets]):
    manifest = Manifest(
        key="gmail",
        name="Gmail",
        description="Imports the Gmail conversations you label for Syna, one item per thread.",
        version=__version__,
        config_model=GmailConfig,
        secrets_model=GmailSecrets,
        capabilities={Capability.PULL, Capability.ACTIONS, Capability.DISCOVERY},
        discovery_field="labels",
    )

    def __init__(self) -> None:
        self._read = GoogleClient("Gmail API", (READ_SCOPE,), requires_user=True)
        # Drafts need their own scope; the connector never sends anything with it.
        self._compose = GoogleClient("Gmail API", (COMPOSE_SCOPE,), requires_user=True)

    async def check(self, ctx: GmailContext) -> CheckResult:
        mailbox = (await self._profile(ctx))["emailAddress"]
        labels = _ids_by_name(await self._labels(ctx))
        missing = [name for name in ctx.config.labels if name.casefold() not in labels]
        if missing:
            return CheckResult.failure(
                f"There is no label named '{missing[0]}' in {mailbox}.", fix=LABEL_FIX
            )
        if ctx.config.query:
            tried = await self._get(
                ctx, "/threads", {"q": ctx.config.query, "maxResults": 1}, allow=(400,)
            )
            if tried.status_code == 400:
                return CheckResult.failure(
                    "Gmail does not understand the search of this connection.",
                    fix="Try the search in the Gmail search box, then copy it here as it is.",
                )
        return CheckResult.success(
            f"Connected to the mailbox {mailbox}. Imported: {self._describe(ctx)}."
        )

    async def discover(self, ctx: GmailContext) -> list[Resource]:
        listed = await self._labels(ctx)
        return [
            Resource(id=label["name"], name=label["name"], description="Gmail label")
            for label in sorted(listed, key=lambda label: label["name"].casefold())
            if label.get("type") == "user"
        ]

    async def estimate(self, ctx: GmailContext) -> Estimate:
        total = 0
        for params in _listings(ctx.config, await self._labels(ctx)):
            page = (await self._get(ctx, "/threads", {**params, "maxResults": 1})).json()
            total += int(page.get("resultSizeEstimate") or 0)
        note = "Approximate count given by Gmail."
        if len(ctx.config.labels) > 1:
            note += " A conversation with several of the labels is counted once for each."
        return Estimate(items=total, note=note)

    async def pull(self, ctx: GmailContext) -> AsyncIterator[Event]:
        labels = await self._labels(ctx)
        listings = _listings(ctx.config, labels)
        profile = await self._profile(ctx)
        mailbox = profile["emailAddress"]
        names = {label["id"]: label["name"] for label in labels if label.get("type") == "user"}
        selection = {"labels": ctx.config.labels, "query": ctx.config.query}
        stored = ctx.cursor
        if stored.get("selection") == selection and stored.get("history_id"):
            state: dict[str, Any] = {
                "selection": selection,
                "history_id": stored["history_id"],
            }
            if "walk" in stored:
                state["walk"] = stored["walk"]
        else:
            # The history id is taken before listing, so nothing falls in between.
            state = _fresh(selection, profile)

        if "walk" in state:
            async for event in self._walk(ctx, state, listings, mailbox, names):
                yield event
            yield Checkpoint(state)
        try:
            async for event in self._history(ctx, state, listings, mailbox, names):
                yield event
        except _HistoryExpired:
            ctx.logger.info("The mailbox history is no longer available, listing again")
            state = _fresh(selection, profile)
            async for event in self._walk(ctx, state, listings, mailbox, names):
                yield event
            yield Checkpoint(state)

    async def _walk(
        self,
        ctx: GmailContext,
        state: dict[str, Any],
        listings: list[dict[str, Any]],
        mailbox: str,
        names: dict[str, str],
    ) -> AsyncIterator[Event]:
        """List the selection, saving the position after every page."""
        walk = state["walk"]
        while walk["index"] < len(listings):
            params = {**listings[walk["index"]], "maxResults": PAGE_SIZE}
            if walk["page"]:
                params["pageToken"] = walk["page"]
            page = (await self._get(ctx, "/threads", params)).json()
            for thread in page.get("threads") or []:
                async for event in self._thread_events(ctx, state, thread["id"], mailbox, names):
                    yield event
            walk["page"] = page.get("nextPageToken")
            if not walk["page"]:
                walk["index"] += 1
            yield Checkpoint(state)
        del state["walk"]

    async def _history(
        self,
        ctx: GmailContext,
        state: dict[str, Any],
        listings: list[dict[str, Any]],
        mailbox: str,
        names: dict[str, str],
    ) -> AsyncIterator[Event]:
        """What changed since the saved history id, one conversation at a time."""
        token = None
        selected: set[str] | None = None
        while True:
            params: dict[str, Any] = {
                "startHistoryId": state["history_id"],
                "maxResults": HISTORY_PAGE_SIZE,
            }
            if token:
                params["pageToken"] = token
            response = await self._get(ctx, "/history", params, allow=(404,))
            if response.status_code == 404:
                raise _HistoryExpired
            page = response.json()
            records = page.get("history") or []
            touched: dict[str, bool] = {}
            for record in records:
                for entry in record.get("messagesAdded") or []:
                    touched.setdefault(entry["message"]["threadId"], False)
                for key in ("messagesDeleted", "labelsAdded", "labelsRemoved"):
                    for entry in record.get(key) or []:
                        touched[entry["message"]["threadId"]] = True
            if touched and selected is None:
                selected = await self._selected(ctx, listings)
            for thread_id, may_have_left in touched.items():
                if thread_id in (selected or set()):
                    async for event in self._thread_events(ctx, state, thread_id, mailbox, names):
                        yield event
                elif may_have_left:
                    # A label removed, a message deleted or moved to spam or trash: the
                    # conversation may have left the selection.
                    yield ItemDelete(thread_id)
                # A new message in a conversation outside the selection changes nothing.
            token = page.get("nextPageToken")
            if token and records:
                state["history_id"] = str(records[-1]["id"])
            elif not token:
                state["history_id"] = str(page.get("historyId") or state["history_id"])
            yield Checkpoint(state)
            if not token:
                return

    async def _thread_events(
        self,
        ctx: GmailContext,
        state: dict[str, Any],
        thread_id: str,
        mailbox: str,
        names: dict[str, str],
    ) -> AsyncIterator[Event]:
        """The conversation as it is now, waiting for the quota of the next minute if needed.

        Giving up at once would read the same page again at every sync, and never pass it.
        """
        for _ in range(QUOTA_WAITS):
            try:
                event = await self._thread_event(ctx, thread_id, mailbox, names)
            except RateLimitedError as refused:
                ctx.logger.info("The Gmail quota of this minute is used up, waiting")
                # What was read so far is stored before the wait, not held open during it.
                yield Checkpoint(state)
                await ctx.sleep(min(refused.retry_after or QUOTA_WAIT, QUOTA_WAIT))
            else:
                yield event
                return
        yield await self._thread_event(ctx, thread_id, mailbox, names)

    async def _thread_event(
        self, ctx: GmailContext, thread_id: str, mailbox: str, names: dict[str, str]
    ) -> Event:
        response = await self._get(ctx, f"/threads/{thread_id}", {"format": "full"}, allow=(404,))
        if response.status_code == 404:
            return ItemDelete(thread_id)
        thread = response.json()
        await self._fetch_large_bodies(ctx, thread)
        item = thread_item(thread, mailbox, names)
        # Only drafts, spam or trash are left: nothing to show.
        return ItemUpsert(item) if item else ItemDelete(thread_id)

    async def _fetch_large_bodies(self, ctx: GmailContext, thread: dict[str, Any]) -> None:
        """Gmail leaves out the data of large body parts; read them separately."""
        for message in visible_messages(thread):
            for part in parts(message.get("payload") or {}):
                body = part.get("body") or {}
                if is_body(part) and body.get("attachmentId") and not body.get("data"):
                    fetched = await self._get(
                        ctx,
                        f"/messages/{message['id']}/attachments/{body['attachmentId']}",
                        {},
                        allow=(404,),
                    )
                    if fetched.status_code == 200:
                        part["body"] = {**body, "data": fetched.json().get("data") or ""}

    @action(
        description=(
            "Save a draft reply in a conversation of the connection. The draft is never "
            "sent: the owner of the mailbox reviews and sends it from Gmail."
        ),
        target=replied,
    )
    async def create_draft_reply(
        self, ctx: GmailContext, input: CreateDraftReplyInput
    ) -> DraftReply:
        mailbox = (await self._profile(ctx))["emailAddress"]
        response = await self._get(
            ctx,
            f"/threads/{input.thread_id}",
            {"format": "metadata", "metadataHeaders": list(REPLY_HEADERS)},
            allow=(404,),
        )
        if response.status_code == 404:
            raise InvalidConfigurationError(
                f"There is no conversation {input.thread_id} in {mailbox}.",
                fix="It may have been deleted: check it in Gmail.",
            )
        messages = visible_messages(response.json())
        listings = _listings(ctx.config, await self._labels(ctx))
        if not messages or input.thread_id not in await self._selected(ctx, listings):
            raise InvalidConfigurationError(
                "This conversation is not part of the connection.",
                fix="Apply one of the labels of the connection to it in Gmail first.",
            )
        draft = {
            "message": {
                "threadId": input.thread_id,
                "raw": encode(reply_message(messages[-1], mailbox, input.body)),
            }
        }
        created = await self._compose.request(
            ctx, "POST", f"{GMAIL}/drafts", json=draft, allow=(400,)
        )
        if created.status_code == 400:
            raise ConnectorError(
                "Gmail did not accept the draft.",
                fix="Check that the conversation still has a message to reply to.",
            )
        return DraftReply(
            draft_id=created.json()["id"],
            thread_id=input.thread_id,
            url=thread_url(mailbox, input.thread_id),
        )

    async def _selected(self, ctx: GmailContext, listings: list[dict[str, Any]]) -> set[str]:
        """Ids of every conversation in the selection right now."""
        found: set[str] = set()
        for params in listings:
            token = None
            while True:
                query = {**params, "maxResults": IDS_PAGE_SIZE}
                if token:
                    query["pageToken"] = token
                page = (await self._get(ctx, "/threads", query)).json()
                found.update(thread["id"] for thread in page.get("threads") or [])
                token = page.get("nextPageToken")
                if not token:
                    break
        return found

    async def _labels(self, ctx: GmailContext) -> list[dict[str, Any]]:
        """Every label of the mailbox, system labels included."""
        return (await self._get(ctx, "/labels", {})).json().get("labels") or []

    async def _profile(self, ctx: GmailContext) -> dict[str, Any]:
        return (await self._get(ctx, "/profile", {})).json()

    def _describe(self, ctx: GmailContext) -> str:
        what = "conversations"
        if ctx.config.labels:
            what += " labelled " + ", ".join(f"'{name}'" for name in ctx.config.labels)
        if ctx.config.query:
            what += f" matching '{ctx.config.query}'"
        return what

    async def _get(
        self, ctx: GmailContext, path: str, params: dict[str, Any], **kwargs: Any
    ) -> httpx.Response:
        return await self._read.request(ctx, "GET", f"{GMAIL}{path}", params=params, **kwargs)


def _ids_by_name(labels: list[dict[str, Any]]) -> dict[str, str]:
    return {label["name"].casefold(): label["id"] for label in labels}


def _listings(config: GmailConfig, labels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The thread listings that make up the selection.

    One listing per label, since Gmail combines several label filters with AND, or the search
    alone. Gmail leaves spam and trash out of every listing.
    """
    query = {"q": config.query} if config.query else {}
    if not config.labels:
        return [query]
    ids = _ids_by_name(labels)
    listings = []
    for name in config.labels:
        if name.casefold() not in ids:
            raise InvalidConfigurationError(
                f"There is no label named '{name}' in this mailbox.", fix=LABEL_FIX
            )
        listings.append({**query, "labelIds": ids[name.casefold()]})
    return listings


def _fresh(selection: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "selection": selection,
        "history_id": str(profile["historyId"]),
        "walk": {"index": 0, "page": None},
    }
