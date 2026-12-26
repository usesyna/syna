"""The pull requests that name a row.

A row with an identifier (a ``unique_id`` property with a prefix: TASK-12) is linked to each
pull request imported into its workspace that writes it in the title, the branch or the
description. A ``pull_requests`` property shows them, each reader only those they read in
the memory, and can move a select or status property when one opens or merges.

The links are found in the background as each pull request changes: they carry no text and nobody
reads them directly. A move happens once for each pull request and moment, whatever is
delivered twice: the state last seen is kept with the link. It is made as the person who
set it up, and only for a pull request that whoever reads the row could read: in the
project of the row, for everyone in it, at most at its level.
"""

import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import events, jobs
from syna.auth.principal import principal_of_user
from syna.databases.models import Database, DatabaseRow, RowPullRequest
from syna.databases.properties import Property, PropertyType, Schema, invalid
from syna.errors import ApiError
from syna.memory.access import readable_items
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages.models import Page, PageKind
from syna.permissions import Principal, Role

if TYPE_CHECKING:
    from syna.databases.access import Reader

LINK = "databases.link_pull_requests"
LINK_ONE = "databases.link_pull_request"
ITEM_TYPE = "pull_request"
# The pull requests of one row a cell shows, the open ones first.
MAX_SHOWN = 20

T = PropertyType
_MOVES = ("opened_option_id", "merged_option_id")


# --- The property -----------------------------------------------------------


def prefixes(schema: Schema) -> list[str]:
    return [
        prop.config["prefix"]
        for prop in schema.active
        if prop.type is T.UNIQUE_ID and prop.config.get("prefix")
    ]


def shown_in(schema: Schema) -> list[Property]:
    return [prop for prop in schema.active if prop.type is T.PULL_REQUESTS]


def _option(target: Property, value: Any) -> str | None:
    if value is None or value == "":
        return None
    for option in target.options:
        if value == option["id"] or str(value).casefold() == option["name"].casefold():
            return option["id"]
    raise invalid(f"{target.name} has no option {value!r}")


def complete_config(
    schema: Schema, config: Mapping[str, Any], previous: Property | None, actor_id: uuid.UUID
) -> dict[str, Any]:
    """The settings, by id. A move counts from when it was chosen: what opened or merged
    before does not move its row."""
    if not prefixes(schema):
        raise invalid(
            "Pull requests are found by the identifier of a row: add an ID property with a "
            "prefix first"
        )
    before = previous.config if previous is not None else {}
    merged = {**before, **config}
    if not merged.get("status_property_id") or not any(merged.get(key) for key in _MOVES):
        return {}
    chosen = str(merged["status_property_id"])
    target = schema.get(chosen) or schema.by_name_folded(chosen)
    if target is None or target.type not in (T.STATUS, T.SELECT) or target.synced:
        raise invalid("Pull requests move a status or select property of this database")
    cleaned: dict[str, Any] = {"status_property_id": target.id}
    for key in _MOVES:
        cleaned[key] = _option(target, merged.get(key))
    if all(before.get(key) == value for key, value in cleaned.items()):
        return {**cleaned, "actor_id": before["actor_id"], "since": before["since"]}
    return {**cleaned, "actor_id": str(actor_id), "since": datetime.now(UTC).isoformat()}


def copied(prop: dict[str, Any]) -> dict[str, Any]:
    """The property of a copied database. It moves nothing until someone asks for it there:
    the moves are made as the person who set them up, who did not set up the copy."""
    if prop.get("type") != T.PULL_REQUESTS:
        return prop
    return {**prop, "config": {}}


# --- Reading ----------------------------------------------------------------


def state_of(meta: Mapping[str, Any]) -> str:
    if meta.get("merged"):
        return "merged"
    if meta.get("state") == "closed":
        return "closed"
    return "draft" if meta.get("draft") else "open"


def merged_at(meta: Mapping[str, Any]) -> datetime | None:
    """When it merged. Its last change says nothing of it; what was imported before this was
    kept does not tell."""
    try:
        when = datetime.fromisoformat(meta["merged_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


async def load(
    session: AsyncSession, reader: "Reader", row_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[MemoryItem]]:
    """The pull requests of these rows this reader may read: the open ones first, then the
    latest. Without a person (a public page, the text indexed for a row) there are none."""
    found: dict[uuid.UUID, list[MemoryItem]] = {row_id: [] for row_id in row_ids}
    if not found or reader.principal is None:
        return found
    linking = (RowPullRequest.row_id.in_(found), RowPullRequest.named)
    named = select(RowPullRequest.item_id).where(*linking)
    readable = readable_items(reader.principal).where(
        MemoryItem.id.in_(named), MemoryItem.trashed_at.is_(None)
    )
    item = aliased(MemoryItem, readable.subquery())
    linked = await session.execute(
        select(item, RowPullRequest.row_id)
        .select_from(RowPullRequest)
        .join(item, item.id == RowPullRequest.item_id)
        .where(*linking)
    )
    for shown, row_id in linked:
        found[row_id].append(shown)
    for items in found.values():
        items.sort(key=lambda item: (item.occurred_at, item.id), reverse=True)
        items.sort(key=lambda item: state_of(item.meta or {}) not in ("open", "draft"))
        del items[MAX_SHOWN:]
    return found


def cell(items: Sequence[MemoryItem]) -> list[dict[str, Any]]:
    return [
        {
            "id": str(item.id),
            "title": item.title or "",
            "number": (item.meta or {}).get("number"),
            "repository": (item.meta or {}).get("repository"),
            "state": state_of(item.meta or {}),
            "url": item.url,
        }
        for item in items
    ]


def text(items: Sequence[MemoryItem]) -> str:
    return ", ".join(
        f"{entry['repository'] or ''}#{entry['number']} {entry['title']} ({entry['state']})"
        for entry in cell(items)
    )


# --- Linking ----------------------------------------------------------------


def _pattern(names: Sequence[str]) -> re.Pattern[str]:
    named = "|".join(map(re.escape, names))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{named})-(\d{{1,9}})(?![A-Za-z0-9])", re.IGNORECASE)


def _numbers(pattern: re.Pattern[str], *texts: Any) -> set[int]:
    return {
        int(match[1])
        for written in texts
        if isinstance(written, str)
        for match in pattern.finditer(written)
    }


def _of_workspace(workspace_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """The databases of a workspace that show pull requests."""
    return (
        select(Database.id)
        .join(Page, Page.id == Database.id)
        .where(
            Page.workspace_id == workspace_id,
            Page.trashed_at.is_(None),
            Database.properties.contains([{"type": T.PULL_REQUESTS.value}]),
        )
        .order_by(Database.id)
    )


async def _on_item(session: AsyncSession, event: events.Event) -> None:
    """A pull request came or changed: look for the rows it names, and it alone. Each change
    has its own job: one that shared the job of an earlier change could start before this one
    is saved, and miss it."""
    if event.target_id is None:
        return
    item = await session.get(MemoryItem, uuid.UUID(str(event.target_id)))
    if item is None or item.kind is not MemoryKind.SOURCE or item.item_type != ITEM_TYPE:
        return
    if await session.scalar(select(_of_workspace(item.workspace_id).exists())):
        await jobs.enqueue(session, LINK_ONE, item_id=item.id)


events.subscribe(
    _on_item,
    actions=[
        "memory_item.create",
        "memory_item.update",
        "memory_item.trash",
        "memory_item.restore",
        "memory_item.move",
        "memory_item.raise_level",
        "memory_item.lower_level",
        "memory_item.change_audience",
    ],
)


async def link_item(session: AsyncSession, item_id: uuid.UUID) -> None:
    """Bring the links of one pull request up to what it says now, in every database of its
    workspace that shows them."""
    workspace_id = await session.scalar(
        select(MemoryItem.workspace_id).where(MemoryItem.id == item_id)
    )
    if workspace_id is None:
        return
    for database_id in list(await session.scalars(_of_workspace(workspace_id))):
        await link(session, database_id, item_id)


async def _on_schema(session: AsyncSession, event: events.Event) -> None:
    if event.target_id is None:
        return
    database_id = uuid.UUID(str(event.target_id))
    properties = await session.scalar(select(Database.properties).where(Database.id == database_id))
    if shown_in(Schema(properties or [])):
        await jobs.enqueue(
            session, LINK, database_id=database_id, idempotency_key=f"{LINK}:{database_id}"
        )


events.subscribe(
    _on_schema,
    actions=[
        "database_property.create",
        "database_property.update",
        "database_property.convert",
        "database_property.restore",
    ],
)


async def _one_at_a_time(session: AsyncSession, database_id: uuid.UUID) -> None:
    """Until the transaction ends, no other job links or moves the rows of this database: an
    older reading never undoes a newer one."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{LINK}:{database_id}", 0)))
    )


async def link(
    session: AsyncSession, database_id: uuid.UUID, item_id: uuid.UUID | None = None
) -> None:
    """Bring the links of a database up to the pull requests of its workspace (its schema
    changed), or to one of them, then make the moves they ask for. Commits as it goes."""
    from syna.databases import rows

    await _one_at_a_time(session, database_id)
    database = await session.get(Database, database_id)
    page = await session.get(Page, database_id)
    if database is None or page is None or page.trashed_at is not None:
        return
    schema = Schema(database.properties)
    names, shown = prefixes(schema), shown_in(schema)
    if not shown:
        return
    scope = [
        MemoryItem.workspace_id == page.workspace_id,
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.item_type == ITEM_TYPE,
        *([] if item_id is None else [MemoryItem.id == item_id]),
    ]
    pattern = _pattern(names) if names else None
    named: dict[uuid.UUID, tuple[set[int], set[int], str]] = {}
    if pattern is not None:
        branch = MemoryItem.meta["branch"].astext
        written = "(" + "|".join(map(re.escape, names)) + ")-[0-9]"
        for item in await session.execute(
            select(MemoryItem.id, MemoryItem.title, MemoryItem.body, MemoryItem.meta).where(
                *scope,
                MemoryItem.trashed_at.is_(None),
                or_(
                    MemoryItem.title.op("~*")(written),
                    MemoryItem.body.op("~*")(written),
                    branch.op("~*")(written),
                ),
            )
        ):
            meta = item.meta or {}
            named[item.id] = (
                _numbers(pattern, item.title, item.body),
                _numbers(pattern, meta.get("branch")),
                state_of(meta),
            )
    numbers = {number for texts, branches, _ in named.values() for number in texts | branches}
    by_number: dict[int, uuid.UUID] = {}
    if numbers:
        for number, row_id in await session.execute(
            select(DatabaseRow.number, DatabaseRow.id)
            .join(Page, Page.id == DatabaseRow.id)
            .where(
                Page.parent_id == database_id,
                Page.kind == PageKind.ROW,
                DatabaseRow.number.in_(numbers),
            )
        ):
            by_number[number] = row_id
    wanted = {
        (by_number[number], pull_id): number in branches
        for pull_id, (texts, branches, _) in named.items()
        for number in texts | branches
        if number in by_number
    }
    existing = {
        (entry.row_id, entry.item_id): entry
        for entry in await session.execute(
            select(
                RowPullRequest.id,
                RowPullRequest.row_id,
                RowPullRequest.item_id,
                RowPullRequest.by_branch,
                RowPullRequest.named,
                RowPullRequest.state,
                MemoryItem.meta.has_key("branch").label("branch_known"),
                MemoryItem.trashed_at.is_not(None).label("trashed"),
            )
            .select_from(RowPullRequest)
            .join(Page, Page.id == RowPullRequest.row_id)
            .join(MemoryItem, MemoryItem.id == RowPullRequest.item_id)
            .where(Page.parent_id == database_id, *scope)
        )
    }
    # GitHub tells the branch of a pull request only when it sends an event: one read again
    # from its list says nothing of it, and keeps the rows its branch named.
    gone = [
        entry.id
        for key, entry in existing.items()
        if entry.named and key not in wanted and not (entry.by_branch and not entry.branch_known)
    ]
    if gone:
        await session.execute(
            update(RowPullRequest).where(RowPullRequest.id.in_(gone)).values(named=False)
        )
    back = [entry.id for key, entry in existing.items() if key in wanted and not entry.named]
    if back:
        await session.execute(
            update(RowPullRequest).where(RowPullRequest.id.in_(back)).values(named=True)
        )
    # What was told of the branch last: this time, or before when nothing is said of it. Also of
    # a link that no longer names the row, which its text alone may bring back.
    for told in (True, False):
        changed = [
            entry.id
            for key, entry in existing.items()
            if entry.branch_known
            and not entry.trashed
            and wanted.get(key, False) is told
            and entry.by_branch is not told
        ]
        if changed:
            await session.execute(
                update(RowPullRequest).where(RowPullRequest.id.in_(changed)).values(by_branch=told)
            )
    new = [key for key in wanted if key not in existing]
    if new:
        await session.execute(
            insert(RowPullRequest)
            .values(
                [
                    {"row_id": row_id, "item_id": pull_id, "by_branch": wanted[row_id, pull_id]}
                    for row_id, pull_id in new
                ]
            )
            .on_conflict_do_nothing()
        )
    states = {pull_id: state for pull_id, (_, _, state) in named.items()}
    touched: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row_id, pull_id in new:
        touched.setdefault(row_id, set()).add(pull_id)
    for (row_id, pull_id), entry in existing.items():
        moved = entry.id in {*gone, *back} or entry.state != states.get(pull_id)
        # One that changed may also have another title, or other readers.
        if moved or (item_id is not None and entry.named):
            touched.setdefault(row_id, set()).add(pull_id)
    await rows.announce_links_change(session, touched)
    await session.commit()
    pending = await session.execute(
        select(RowPullRequest.row_id, RowPullRequest.item_id, RowPullRequest.state, MemoryItem.meta)
        .join(Page, Page.id == RowPullRequest.row_id)
        .join(MemoryItem, MemoryItem.id == RowPullRequest.item_id)
        .where(Page.parent_id == database_id, RowPullRequest.named, *scope)
        # In the order they happened, so that the last one decides.
        .order_by(MemoryItem.occurred_at, MemoryItem.id)
    )
    for entry in pending.all():
        if entry.state != state_of(entry.meta or {}):
            await _settle(session, database_id, entry.row_id, entry.item_id)


async def _settle(
    session: AsyncSession, database_id: uuid.UUID, row_id: uuid.UUID, item_id: uuid.UUID
) -> None:
    """Keep the state of a pull request with its link and, when it just opened or merged,
    move the row: both or neither, once. The jobs of the pull requests of a row run in any
    order: what happened before the last move of the row leaves it where it is."""
    await _one_at_a_time(session, database_id)
    item = await session.get(MemoryItem, item_id, populate_existing=True)
    if item is None:
        return
    state = state_of(item.meta or {})
    entry = await session.scalar(
        select(RowPullRequest)
        .where(RowPullRequest.row_id == row_id, RowPullRequest.item_id == item_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if entry is None or not entry.named or entry.state == state:
        await session.rollback()
        return
    before, entry.state = entry.state, state
    await session.flush()
    moment = "merged_option_id" if state == "merged" else "opened_option_id"
    happened = merged_at(item.meta or {}) if state == "merged" else item.source_created_at
    # A draft made ready opened once already; one closed and opened again opens again.
    new = state == "merged" or (state != "closed" and before in (None, "closed"))
    # Opened again, it happened at its last change: only the first opening has its own time.
    again = state != "merged" and before == "closed"
    when = (item.source_updated_at if again else None) or happened
    if new and happened is not None and when is not None:
        properties = await session.scalar(
            select(Database.properties).where(Database.id == database_id)
        )
        schema = Schema(properties or [])
        for prop in shown_in(schema):
            await _move(session, schema, prop, moment, happened, when, entry, item)
    await session.commit()


async def _move(
    session: AsyncSession,
    schema: Schema,
    prop: Property,
    moment: str,
    happened: datetime,
    when: datetime,
    entry: RowPullRequest,
    item: MemoryItem,
) -> None:
    from syna.databases import rows
    from syna.databases.access import get_row

    config = prop.config
    target = schema.get(str(config.get("status_property_id")))
    option_id = config.get(moment)
    if (
        target is None
        or not option_id
        or target.option(option_id) is None
        or happened < datetime.fromisoformat(config["since"])
    ):
        return
    others = await session.scalars(
        select(RowPullRequest.moved[target.id].astext).where(
            RowPullRequest.row_id == entry.row_id,
            RowPullRequest.item_id != entry.item_id,
            RowPullRequest.moved.has_key(target.id),
        )
    )
    if any(datetime.fromisoformat(moved) > when for moved in others):
        return
    try:
        principal = await principal_of_user(session, uuid.UUID(config["actor_id"]))
        found = await get_row(session, principal, entry.row_id, Role.EDITOR)
        if not await _open_to_readers(session, principal, found.page, item):
            return
        if found.row is None or found.row.values.get(target.id) != option_id:
            await rows.update_row(session, principal, found, values={target.id: option_id})
        entry.moved = {**entry.moved, target.id: when.isoformat()}
    except ApiError as error:
        # The row, its status or the access of who set it up went away: nothing to move.
        if error.status_code >= 500 or error.code == "database.conflict":
            raise


async def _open_to_readers(
    session: AsyncSession, principal: Principal, row: Page, item: MemoryItem
) -> bool:
    """Whether everyone who reads the row may know of the pull request that moves it."""
    return (
        item.project_id == row.project_id
        and item.audience_id is None
        and item.level_rank <= row.level_rank
        and await session.scalar(
            readable_items(principal, project_id=row.project_id)
            .where(MemoryItem.id == item.id)
            .with_only_columns(MemoryItem.id)
        )
        is not None
    )
