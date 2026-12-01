"""Incremental, read-only IMAP pulls. Only per-folder UID positions survive a sync."""

import asyncio
import imaplib
import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from itertools import batched

from syna_connector_sdk import (
    Capability,
    Checkpoint,
    CheckResult,
    Connector,
    ConnectorError,
    Context,
    Cursor,
    Estimate,
    Event,
    Item,
    ItemUpsert,
    Manifest,
    Resource,
)

from .config import ImapConfig, ImapSecrets
from .mapping import Mail, identifiers, thread_item
from .mime import parts
from .text import html_to_text, trim_reply
from .version import __version__
from .wire import examine, folders, protocol_error, quote, selected, session, values

BATCH_SIZE = 50
MAX_PART_BYTES = 1_048_576  # Largest text part read from the server.
MAX_THREAD_MESSAGES = 100  # Messages read to build one conversation.
INDEX_CHUNK = 500  # UIDs per header fetch when indexing a folder.
SEARCH_LIMIT = 25  # Header searches per folder before its headers are indexed instead.
type ImapContext = Context[ImapConfig, ImapSecrets]
type Location = tuple[str, int]


def _search(client: imaplib.IMAP4, *criteria: str) -> list[int]:
    status, rows = client.uid("SEARCH", None, "UNDELETED", "UNDRAFT", *criteria)
    if status != "OK":
        raise protocol_error()
    return sorted(int(uid) for uid in (rows[0] or b"").split())


def _fetch(client: imaplib.IMAP4, uid: int, query: str) -> list:
    status, rows = client.uid("FETCH", str(uid), f"({query})")
    if status != "OK":
        raise protocol_error()
    return rows


def _literal(rows: list) -> bytes | None:
    return next((row[1] for row in rows if isinstance(row, tuple)), None)


def _since(config: ImapConfig) -> tuple[str, ...]:
    if config.max_age_days is None:
        return ()
    day = datetime.now(UTC) - timedelta(days=config.max_age_days)
    return "SINCE", f"{day.day:02}-{imaplib.Months[day.month]}-{day.year}"


class _Walk:
    """Hold a snapshot of the UID bounds while switching between selected folders."""

    def __init__(self, client: imaplib.IMAP4, config: ImapConfig, cursor: Cursor):
        self.client = client
        self.config = config
        self.names = selected(client, config)
        self.current = ""
        self.state = {}
        self.upper = {}
        self.pending = {}
        self.index: dict[str, dict[str, set[int]]] = {}
        self.searches: dict[str, int] = {}
        self.done: set[Location] = set()
        for folder, wire in self.names.items():
            validity, next_uid = examine(client, wire)
            self.current = folder
            stored = cursor.get(folder, {})
            resume = stored.get("uidvalidity") == validity
            last = stored["last_uid"] if resume else 0
            if next_uid:
                upper = next_uid - 1
            else:
                status, rows = client.uid("SEARCH", None, "ALL")
                if status != "OK":
                    raise protocol_error()
                upper = max(map(int, (rows[0] or b"").split()), default=0)
            self.upper[folder] = upper
            self.state[folder] = {"uidvalidity": validity, "last_uid": last}
            # A resumed first walk must keep its original SINCE date, even if a backdated
            # message has a high UID. Mail appended after the first snapshot has no age limit.
            initial = stored.get("initial") if resume else None
            if not resume and config.max_age_days:
                initial = {"through": upper, "since": _since(config)[1]}
            pending = []
            if initial and last < initial["through"]:
                self.state[folder]["initial"] = initial
                through = initial["through"]
                pending = _search(client, "UID", f"{last + 1}:{through}", "SINCE", initial["since"])
                last = through
            if upper > last:
                pending.extend(_search(client, "UID", f"{last + 1}:{upper}"))
            self.pending[folder] = pending

    def select(self, folder: str) -> None:
        if self.current != folder:
            validity, _ = examine(self.client, self.names[folder])
            if validity != self.state[folder]["uidvalidity"]:
                raise ConnectorError(
                    "The server renumbered a folder during the sync.",
                    fix="Run the sync again to read the folder with its new UIDVALIDITY.",
                )
            self.current = folder

    def headers(self, location: Location) -> tuple[EmailMessage, datetime | None] | None:
        folder, uid = location
        self.select(folder)
        rows = _fetch(self.client, uid, "INTERNALDATE BODY.PEEK[HEADER]")
        for row in rows:
            if isinstance(row, tuple):
                prefix, data = row
                # INTERNALDATE may follow the literal in the response.
                description = b" ".join([prefix, *(r for r in rows if isinstance(r, bytes))])
                date = re.search(rb'INTERNALDATE "([^"]+)"', description, re.I)
                received = parsedate_to_datetime(date[1].decode()).astimezone(UTC) if date else None
                return BytesHeaderParser(policy=policy.default).parsebytes(data), received
        return None  # Expunged between SEARCH and FETCH.

    def read(
        self, location: Location, head: EmailMessage, received: datetime | None
    ) -> Mail | None:
        folder, uid = location
        self.select(folder)
        response = values(_fetch(self.client, uid, "BODYSTRUCTURE"))
        if not response:
            return None
        structure = None
        for fields in response:
            if isinstance(fields, list):
                for key, value in zip(fields[::2], fields[1::2], strict=True):
                    if isinstance(key, bytes) and key.upper() == b"BODYSTRUCTURE":
                        structure = value
        if not isinstance(structure, list):
            raise protocol_error()

        def part_headers(section: str) -> EmailMessage:
            raw = _literal(_fetch(self.client, uid, f"BODY.PEEK[{section}.MIME]"))
            if raw is None:
                # A partially read conversation must not advance the checkpoint.
                raise ConnectorError(
                    "A message part disappeared while reading the conversation.",
                    fix="Run the sync again to read the current messages.",
                )
            return BytesHeaderParser(policy=policy.default).parsebytes(raw)

        leaves = list(parts(structure, head, part_headers))
        files = [name for part in leaves if (name := part.headers.get_filename())]
        bodies = [part for part in leaves if not part.headers.get_filename()]
        plain = [part for part in bodies if part.headers.get_content_type() == "text/plain"]
        text = []
        truncated = False
        for part in plain or bodies:
            # Ask for one byte more than the cap to tell a cut part from one that just fits.
            query = f"BODY.PEEK[{part.section}]<0.{MAX_PART_BYTES + 1}>"
            raw = _literal(_fetch(self.client, uid, query))
            if raw is None:
                return None
            if len(raw) > MAX_PART_BYTES:
                raw, truncated = raw[:MAX_PART_BYTES], True
            body = part.decode(raw)
            text.append(body if plain else html_to_text(body))
        return Mail(head, folder, trim_reply("\n\n".join(text)), files, received, truncated)

    def related(self, identifier: str) -> Iterator[Location]:
        for folder, upper in self.upper.items():
            if not upper:
                continue
            self.select(folder)
            if folder in self.index or self.searches.get(folder, 0) >= SEARCH_LIMIT:
                uids = sorted(self.indexed(folder).get(identifier, ()))
            else:
                self.searches[folder] = self.searches.get(folder, 0) + 1
                token = quote(identifier)
                uids = _search(
                    self.client,
                    "UID",
                    f"1:{upper}",
                    "OR",
                    "HEADER",
                    "Message-ID",
                    token,
                    "OR",
                    "HEADER",
                    "References",
                    token,
                    "HEADER",
                    "In-Reply-To",
                    token,
                )
            yield from ((folder, uid) for uid in uids)

    def indexed(self, folder: str) -> dict[str, set[int]]:
        """Map each identifier to the UIDs naming it, from one pass over the folder's headers.

        Header searches scan the whole folder on the server. After a few of them, one pass
        over the headers is cheaper and answers every later lookup of the sync.
        """
        if folder not in self.index:
            found: dict[str, set[int]] = {}
            fields = "(FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID REFERENCES IN-REPLY-TO)])"
            for start in range(1, self.upper[folder] + 1, INDEX_CHUNK):
                end = min(start + INDEX_CHUNK - 1, self.upper[folder])
                status, rows = self.client.uid("FETCH", f"{start}:{end}", fields)
                if status != "OK":
                    raise protocol_error()
                for position, row in enumerate(rows):
                    if not isinstance(row, tuple):
                        continue
                    # FLAGS may follow the literal in the response.
                    tail = rows[position + 1] if position + 1 < len(rows) else b""
                    info = row[0] + (tail if isinstance(tail, bytes) else b"")
                    uid = re.search(rb"UID (\d+)", info)
                    if not uid or re.search(rb"\\(?:Deleted|Draft)\b", info, re.I):
                        continue
                    own, parents = identifiers(
                        BytesHeaderParser(policy=policy.default).parsebytes(row[1])
                    )
                    for name in {own, *parents} - {""}:
                        found.setdefault(name, set()).add(int(uid[1]))
            self.index[folder] = found
        return self.index[folder]

    def thread(self, seed: Location) -> Item | None:
        """Follow both ends of each header edge, including siblings with an absent parent."""
        todo: list[tuple[Location, str]] = [(seed, "")]
        visited: set[Location] = set()
        searched: set[str] = set()
        messages = []
        partial = False
        while todo:
            location, match = todo.pop()
            if location in visited:
                continue
            result = self.headers(location)
            if result is None:
                continue
            head, received = result
            own, parents = identifiers(head)
            links = {own, *parents} - {""}
            # HEADER searches for substrings. Only exact Message-ID tokens form edges.
            if match and match not in links:
                continue
            visited.add(location)
            if len(messages) < MAX_THREAD_MESSAGES:
                message = self.read(location, head, received)
                if message:
                    messages.append(message)
            else:
                # Keep walking the headers so the rest of a huge conversation is not replayed
                # as a seed with another root, but leave its bodies unread.
                partial = True
            for identifier in sorted(links - searched):
                searched.add(identifier)
                todo.extend(
                    (hit, identifier) for hit in self.related(identifier) if hit not in visited
                )
        self.done.update(visited)
        return thread_item(messages, self.config, partial) if messages else None

    def batches(self) -> Iterator[list[Event]]:
        for folder, pending in self.pending.items():
            state = self.state[folder]
            if not pending:
                state["last_uid"] = self.upper[folder]
                state.pop("initial", None)
                yield [Checkpoint(self.state)]
                continue
            for batch in batched(pending, BATCH_SIZE):
                events: list[Event] = []
                for uid in batch:
                    location = (folder, uid)
                    if location not in self.done and (item := self.thread(location)):
                        events.append(ItemUpsert(item))
                state["last_uid"] = self.upper[folder] if batch[-1] == pending[-1] else batch[-1]
                if state["last_uid"] >= state.get("initial", {}).get("through", 0):
                    state.pop("initial", None)
                events.append(Checkpoint(self.state))
                yield events


def _batches(ctx: ImapContext) -> Iterator[list[Event]]:
    with session(ctx.config, ctx.secrets) as client:
        yield from _Walk(client, ctx.config, ctx.cursor).batches()


class ImapConnector(Connector[ImapConfig, ImapSecrets]):
    manifest = Manifest(
        key="imap",
        name="IMAP mail",
        version=__version__,
        description="Imports conversations from selected IMAP mail folders.",
        config_model=ImapConfig,
        secrets_model=ImapSecrets,
        capabilities={Capability.PULL, Capability.DISCOVERY},
        discovery_field="folders",
    )

    async def check(self, ctx: ImapContext) -> CheckResult:
        def check() -> CheckResult:
            with session(ctx.config, ctx.secrets) as client:
                for wire in selected(client, ctx.config).values():
                    examine(client, wire)
            label = ctx.config.mailbox_label or ctx.config.mailbox
            return CheckResult.success(f"Opened the selected folders read-only in {label}.")

        try:
            return await asyncio.to_thread(check)
        except ConnectorError as error:
            return CheckResult.from_error(error)

    async def discover(self, ctx: ImapContext) -> list[Resource]:
        def discover() -> list[Resource]:
            with session(ctx.config, ctx.secrets) as client:
                return [
                    Resource(id=name, name=name, description="IMAP folder")
                    for name in sorted(folders(client), key=str.casefold)
                ]

        return await asyncio.to_thread(discover)

    async def estimate(self, ctx: ImapContext) -> Estimate:
        def estimate() -> Estimate:
            with session(ctx.config, ctx.secrets) as client:
                total = 0
                for wire in selected(client, ctx.config).values():
                    examine(client, wire)
                    total += len(_search(client, *_since(ctx.config)))
            return Estimate(
                items=total,
                note="Message count across selected folders, before grouping conversations.",
            )

        return await asyncio.to_thread(estimate)

    async def pull(self, ctx: ImapContext) -> AsyncIterator[Event]:
        batches = _batches(ctx)
        try:
            while True:
                reading = asyncio.create_task(asyncio.to_thread(next, batches, None))
                try:
                    batch = await asyncio.shield(reading)
                except asyncio.CancelledError:
                    # Let the worker release the socket before closing its generator.
                    await reading
                    raise
                if batch is None:
                    break
                for event in batch:
                    yield event
        finally:
            await asyncio.to_thread(batches.close)
