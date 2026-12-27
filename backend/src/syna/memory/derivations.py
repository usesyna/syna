"""Summaries: what they were derived from, whether they need a redo, whether they may be stale.

A summary is a fact or the mirror of a page. Ask and the search show three things of it:

* **derived from**: the items it was written from. For a fact, its evidence; for a page,
  the links people and agents set (:class:`MemoryDerivation`). A reader is shown only the
  sources they can read themselves; the link never changes who reads either side.
* **needs redo**: a person or an agent says it must be written again. A signal, never a
  verification: it is cleared only when the summary is rewritten or a person confirms it.
* **possibly stale**: a source changed after the summary was written. For a fact, its
  ``evidence_changed`` flag; for a page, a source whose content no longer has the hash
  pinned when the link was made or the page last rewritten. Removing the link of such a
  source keeps it so (``stale_since``): only a rewrite or a person's confirmation clears it.

Both flags are shown to every reader of the summary. Functions flush; the caller commits.
"""

import hmac
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from pydantic_core import to_json
from sqlalchemy import (
    ColumnElement,
    Uuid,
    and_,
    bindparam,
    case,
    cast,
    delete,
    func,
    inspect,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna.config import get_settings
from syna.db import matches_ids
from syna.memory import access
from syna.memory.access import ReferenceState
from syna.memory.errors import Conflict, ItemNotFound, RuleViolation
from syna.memory.models import (
    WHITEBOARD_SOURCE_TYPE,
    FactEvidence,
    MemoryDerivation,
    MemoryItem,
    MemoryKind,
)
from syna.permissions import Principal

__all__ = [
    "MAX_NOTE_LENGTH",
    "MAX_SOURCES",
    "Shown",
    "Signals",
    "changed_at",
    "changed_since_pinned",
    "clear_redo",
    "confirm",
    "contents",
    "ensure_revision",
    "flagged",
    "keep_unmirrored",
    "mirror_ids",
    "page_mirror",
    "rebase_evidence",
    "request_redo",
    "rewritten",
    "set_sources",
    "shown",
    "signals",
    "snapshot",
    "sources_among",
    "sources_removed",
    "summary",
]

MAX_SOURCES = 20
MAX_NOTE_LENGTH = 500

# The summary columns of an item, deferred (see ``MemoryItem``).
_COLUMNS = (
    "redo_requested_at",
    "redo_requested_by_id",
    "redo_requested_by_agent",
    "redo_note",
    "stale_since",
    "written_at",
    "content_changed_at",
    "synced_mark_at",
    "audience_held",
)

# The pin of a link to a source that changed after the summary was written: it never equals
# a content hash, so the summary is possibly stale until it is rewritten or confirmed.
CHANGED = ""


@dataclass(frozen=True, slots=True)
class Signals:
    """What is known of a summary, whoever reads it. ``source_ids`` holds every source,
    readable or not: filter them before they are shown (:func:`shown`)."""

    needs_redo: bool = False
    possibly_stale: bool = False
    source_ids: tuple[uuid.UUID, ...] = ()
    redo_requested_at: datetime | None = None
    redo_note: str | None = None
    redo_requested_by_agent: bool | None = None

    @property
    def flagged(self) -> bool:
        return self.needs_redo or self.possibly_stale


@dataclass(frozen=True, slots=True)
class Shown:
    """A summary as a reader sees it: the sources they can read, and both flags."""

    needs_redo: bool = False
    possibly_stale: bool = False
    derived_from: tuple[MemoryItem, ...] = ()
    redo_requested_at: datetime | None = None
    redo_note: str | None = None
    redo_requested_by_agent: bool | None = None
    # The summary itself, opaque (:func:`summary`): its text and what it was set against.
    version: str = ""

    @property
    def flagged(self) -> bool:
        return self.needs_redo or self.possibly_stale

    @property
    def revision(self) -> str:
        """What the reader is shown of the summary, as a short token: a redo asked again,
        a source of theirs that changed since, or the summary written or confirmed again
        gives another one."""
        shown = [
            self.redo_requested_at.isoformat() if self.redo_requested_at else None,
            self.needs_redo,
            self.possibly_stale,
            sorted((str(item.id), item.content_hash) for item in self.derived_from),
            self.version,
        ]
        # Keyed: what it covers of sources the reader cannot read cannot be guessed from it.
        key = get_settings().secret_key.get_secret_value().encode()
        return hmac.digest(key, b"summary-revision:" + to_json(shown), "sha256").hex()[:32]


NOTHING = Signals()


async def signals(
    session: AsyncSession,
    item_ids: Collection[uuid.UUID],
    *,
    readable_by: Principal | None = None,
    max_level_rank: int | None = None,
) -> dict[uuid.UUID, Signals]:
    """The signals of the items that have any. The caller must be allowed to read the items;
    with ``readable_by``, only those that principal reads (at or below ``max_level_rank``)
    as each statement here runs: what was checked before may have changed since."""
    ids: Any = list(set(item_ids))
    if not ids:
        return {}
    if readable_by is not None:
        visible = access.readable_items(readable_by).where(MemoryItem.id.in_(ids))
        if max_level_rank is not None:
            visible = visible.where(MemoryItem.level_rank <= max_level_rank)
        # Its own statement within each read below: never correlated with their items.
        ids = visible.with_only_columns(MemoryItem.id).correlate(None)
    rows = (
        await session.execute(
            select(
                MemoryItem.id,
                MemoryItem.kind,
                MemoryItem.evidence_changed,
                MemoryItem.redo_requested_at,
                MemoryItem.redo_note,
                MemoryItem.redo_requested_by_agent,
                MemoryItem.stale_since,
            ).where(MemoryItem.id.in_(ids))
        )
    ).all()
    # A source page whose new text is stored and not mirrored yet already changed: it counts
    # at once, as it does in the revision of the summary (:func:`_state`).
    source = aliased(MemoryItem)
    page, on, unmirrored = _mirrored_page(source)
    linked = aliased(MemoryItem)
    linked_page, linked_on, linked_unmirrored = _mirrored_page(linked)
    links = (
        select(
            FactEvidence.fact_id.label("item_id"),
            FactEvidence.source_id,
            linked_unmirrored.is_not(None).label("changed"),
            FactEvidence.created_at,
            FactEvidence.id,
        )
        .join(linked, linked.id == FactEvidence.source_id)
        .outerjoin(linked_page, linked_on)
        .where(FactEvidence.fact_id.in_(ids))
        .union_all(
            select(
                MemoryDerivation.item_id,
                MemoryDerivation.source_id,
                or_(
                    MemoryDerivation.content_hash != source.content_hash,
                    unmirrored.is_not(None),
                ).label("changed"),
                MemoryDerivation.created_at,
                MemoryDerivation.id,
            )
            .join(source, source.id == MemoryDerivation.source_id)
            .outerjoin(page, on)
            .where(MemoryDerivation.item_id.in_(ids))
        )
        .subquery()
    )
    sources: dict[uuid.UUID, list[uuid.UUID]] = {}
    changed: set[uuid.UUID] = set()
    for item_id, source_id, source_changed in await session.execute(
        select(links.c.item_id, links.c.source_id, links.c.changed).order_by(
            links.c.created_at, links.c.id
        )
    ):
        sources.setdefault(item_id, []).append(source_id)
        if source_changed:
            changed.add(item_id)
    result = {}
    for item_id, kind, evidence_changed, redo_requested_at, note, by_agent, stale_since in rows:
        stale = (
            stale_since is not None
            or item_id in changed
            or (kind is MemoryKind.FACT and evidence_changed)
        )
        found = Signals(
            needs_redo=redo_requested_at is not None,
            possibly_stale=bool(stale),
            source_ids=tuple(sources.get(item_id, ())),
            redo_requested_at=redo_requested_at,
            redo_note=note,
            redo_requested_by_agent=by_agent,
        )
        if found != NOTHING:
            result[item_id] = found
    return result


async def shown(
    session: AsyncSession,
    principal: Principal,
    item_ids: Collection[uuid.UUID],
    *,
    max_level_rank: int | None = None,
    recheck: bool = False,
) -> dict[uuid.UUID, Shown]:
    """The signals of items the caller reads, with only the sources the caller reads too,
    and with ``max_level_rank`` only those at or below it. With ``recheck``, the signals of
    an item the caller no longer reads as they are read are left out too.

    Only those sources are loaded: an agent's call must not hold a row it cannot read, nor
    one above the level it limited itself to."""
    found = await signals(
        session,
        item_ids,
        readable_by=principal if recheck else None,
        max_level_rank=max_level_rank if recheck else None,
    )
    wanted = {source for entry in found.values() for source in entry.source_ids}
    query = access.readable_items(principal).where(MemoryItem.id.in_(wanted))
    if max_level_rank is not None:
        query = query.where(MemoryItem.level_rank <= max_level_rank)
    sources = list(await session.scalars(query)) if wanted else []
    readable = {item.id: item for item in await access.as_read(session, principal, sources)}
    return {
        item_id: Shown(
            needs_redo=entry.needs_redo,
            possibly_stale=entry.possibly_stale,
            derived_from=tuple(
                readable[source] for source in entry.source_ids if source in readable
            ),
            redo_requested_at=entry.redo_requested_at,
            redo_note=entry.redo_note,
            redo_requested_by_agent=entry.redo_requested_by_agent,
        )
        for item_id, entry in found.items()
    }


_UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


def _mirrored_page(item: type[MemoryItem]) -> tuple[Any, ColumnElement[bool], ColumnElement[Any]]:
    """For ``item`` in a query: the page it mirrors (to outer join on the condition given),
    and when that page's new text was stored if its mirror has not taken it in yet. A
    content hash and that time read in one statement are one state of the item."""
    from syna.pages.models import Page  # the pages domain imports the memory

    page = aliased(Page)
    on = and_(
        item.kind == MemoryKind.PAGE,
        item.source_type != WHITEBOARD_SOURCE_TYPE,
        page.id == case((item.external_id.regexp_match(_UUID), cast(item.external_id, Uuid))),
    )
    mark = page.memory_sync_requested_at
    unmirrored = case(
        (
            and_(mark.is_not(None), item.synced_mark_at.is_distinct_from(mark)),
            mark,
        )
    )
    return page, on, unmirrored


async def contents(
    session: AsyncSession, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, datetime | None]]:
    """The content hash of each item now, and for one that mirrors a page whose new text is
    stored and not taken in yet, when it was stored: its content already changed then."""
    page, on, unmirrored = _mirrored_page(MemoryItem)
    rows = await session.execute(
        select(MemoryItem.id, MemoryItem.content_hash, unmirrored)
        .outerjoin(page, on)
        .where(MemoryItem.id.in_(item_ids))
    )
    return {item_id: (content_hash, mark) for item_id, content_hash, mark in rows}


def changed_since_pinned(pin: str, now: tuple[str, datetime | None] | None) -> bool:
    """Whether a source changed since it was pinned, its stored unmirrored text included."""
    return now is None or now[0] != pin or now[1] is not None


async def _state(session: AsyncSession, item_id: uuid.UUID) -> tuple[str, dict[uuid.UUID, str]]:
    """The summary as it is beyond what a reader is shown, as a digest, and the content hash
    of each of its sources now, read in one statement each: its text, when it was latched
    stale, the pin of every source and its content now, readable or not, and for the
    summary and every source that mirrors a page, a page text stored and not taken in yet.
    The digest only ever reaches a reader inside a keyed revision."""
    page, on, unmirrored = _mirrored_page(MemoryItem)
    item = (
        await session.execute(
            select(MemoryItem.content_hash, MemoryItem.stale_since, unmirrored)
            .outerjoin(page, on)
            .where(MemoryItem.id == item_id)
        )
    ).one_or_none()
    source = aliased(MemoryItem)
    source_page, source_on, source_unmirrored = _mirrored_page(source)
    links = (
        select(FactEvidence.source_id, FactEvidence.content_hash.label("pin"))
        .where(FactEvidence.fact_id == item_id)
        .union_all(
            select(MemoryDerivation.source_id, MemoryDerivation.content_hash).where(
                MemoryDerivation.item_id == item_id
            )
        )
        .subquery()
    )
    rows = (
        await session.execute(
            select(links.c.source_id, links.c.pin, source.content_hash, source_unmirrored)
            .join(source, source.id == links.c.source_id)
            .outerjoin(source_page, source_on)
        )
    ).all()
    state = [
        list(item) if item else None,
        sorted((str(source_id), pin, now, mark) for source_id, pin, now, mark in rows),
    ]
    current = {source_id: now for source_id, _, now, _ in rows}
    return sha256(to_json(state)).hexdigest(), current


async def summary(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> Shown:
    """One summary as the caller is shown it, with its revision (``Shown.revision``)."""
    found = (await shown(session, principal, [item_id])).get(item_id) or Shown()
    version, _ = await _state(session, item_id)
    return replace(found, version=version)


def flagged(item: type[MemoryItem] = MemoryItem) -> ColumnElement[bool]:
    """In SQL, whether ``item`` is a flagged summary (see :func:`signals`)."""
    source = aliased(MemoryItem)
    page, on, unmirrored = _mirrored_page(source)
    changed = (
        select(MemoryDerivation.id)
        .join(source, source.id == MemoryDerivation.source_id)
        .outerjoin(page, on)
        .where(
            MemoryDerivation.item_id == item.id,
            or_(MemoryDerivation.content_hash != source.content_hash, unmirrored.is_not(None)),
        )
        .correlate(item)
        .exists()
    )
    evidence = aliased(MemoryItem)
    evidence_page, evidence_on, evidence_unmirrored = _mirrored_page(evidence)
    pending = (
        select(FactEvidence.id)
        .join(evidence, evidence.id == FactEvidence.source_id)
        .outerjoin(evidence_page, evidence_on)
        .where(FactEvidence.fact_id == item.id, evidence_unmirrored.is_not(None))
        .correlate(item)
        .exists()
    )
    return or_(
        item.redo_requested_at.is_not(None),
        item.stale_since.is_not(None),
        and_(item.kind == MemoryKind.FACT, item.evidence_changed.is_(True)),
        changed,
        pending,
    )


async def sources_among(
    session: AsyncSession, item_ids: Collection[uuid.UUID], among: Collection[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """For each of ``item_ids`` that has any, its sources that are among ``among``: the
    evidence of a fact, the sources linked to a page."""
    if not item_ids or not among:
        return {}
    ids, wanted = list(item_ids), list(among)
    links = (
        select(FactEvidence.fact_id, FactEvidence.source_id)
        .where(FactEvidence.fact_id.in_(ids), FactEvidence.source_id.in_(wanted))
        .union_all(
            select(MemoryDerivation.item_id, MemoryDerivation.source_id).where(
                MemoryDerivation.item_id.in_(ids), MemoryDerivation.source_id.in_(wanted)
            )
        )
    )
    found: dict[uuid.UUID, set[uuid.UUID]] = {}
    for item_id, source_id in await session.execute(links):
        found.setdefault(item_id, set()).add(source_id)
    return found


async def snapshot(session: AsyncSession) -> None:
    """End the transaction of the caller (a write is committed) and start one that reads
    a single snapshot: who may read a summary and what it shows are read together."""
    await session.commit()
    await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})


async def mirror_ids(
    session: AsyncSession, page_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The mirror item of each page that has one."""
    if not page_ids:
        return {}
    rows = await session.execute(
        select(MemoryItem.external_id, MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
            matches_ids(MemoryItem.external_id, [str(page_id) for page_id in page_ids]),
        )
    )
    return {uuid.UUID(external_id): item_id for external_id, item_id in rows}


async def page_flags(session: AsyncSession, page_id: uuid.UUID) -> tuple[bool, bool]:
    """Whether a page may be outdated, as (needs redo, possibly stale): what every reader of
    it sees, a public one included. Never who asked, why, or what it was written from."""
    mirror_id = (await mirror_ids(session, [page_id])).get(page_id)
    found = (await signals(session, [mirror_id])).get(mirror_id) if mirror_id else None
    return (found.needs_redo, found.possibly_stale) if found else (False, False)


async def page_mirror(session: AsyncSession, page_id: uuid.UUID) -> MemoryItem | None:
    """The mirror of a page the caller already reached through the pages domain, locked.
    None while the page is not mirrored yet."""
    return await session.scalar(
        select(MemoryItem)
        .where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
            MemoryItem.external_id == str(page_id),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _load(session: AsyncSession, item: MemoryItem) -> None:
    """Load the deferred summary columns of an item that does not have them yet."""
    missing = [name for name in _COLUMNS if name in inspect(item).unloaded]
    if missing:
        await session.refresh(item, missing)


def _ensure_summary(item: MemoryItem) -> None:
    if item.kind not in (MemoryKind.FACT, MemoryKind.PAGE) or (
        item.source_type == WHITEBOARD_SOURCE_TYPE
    ):
        raise RuleViolation("Only a page or a fact can be flagged as a summary")


async def set_sources(
    session: AsyncSession,
    principal: Principal,
    item: MemoryItem,
    source_ids: Sequence[uuid.UUID],
    *,
    agent: bool,
    revision: str | None = None,
) -> None:
    """Set what the mirror of a page was derived from (the caller may edit the page).

    Every source must be an item of the same workspace that the caller reads. Links to
    sources the caller cannot read are kept as they are: they never saw them. A new link
    pins the source as it is now, unless it changed after the page was written: the page
    is then possibly stale at once. A link kept keeps its pin. With ``revision``, only if
    the summary is still what the caller was shown (:func:`ensure_revision`).
    """
    if item.kind is not MemoryKind.PAGE or item.source_type == WHITEBOARD_SOURCE_TYPE:
        raise RuleViolation("A fact is derived from its evidence: only pages link to sources")
    ids = list(dict.fromkeys(source_ids))
    if item.id in ids:
        raise RuleViolation("A page cannot be derived from itself")
    if len(ids) > MAX_SOURCES:
        raise RuleViolation(f"A page can be derived from at most {MAX_SOURCES} items")
    wanted = await access.resolve_references(
        session, principal, ids, workspace_id=item.workspace_id
    )
    if any(wanted[source].state is not ReferenceState.AVAILABLE for source in ids):
        raise ItemNotFound("A source was not found")
    if revision is not None:
        await ensure_revision(session, principal, item, revision)
    current = {
        link.source_id: link
        for link in await session.scalars(
            select(MemoryDerivation).where(MemoryDerivation.item_id == item.id).with_for_update()
        )
    }
    seen = (
        set(
            await session.scalars(
                access.readable_items(principal)
                .with_only_columns(MemoryItem.id)
                .where(MemoryItem.id.in_(current))
            )
        )
        if current
        else set()
    )
    dropped = [source for source in current if source not in wanted and source in seen]
    # The limit counts only what the caller reads: links they never saw stay, uncounted, so
    # that a refusal says nothing of them.
    if dropped:
        now = await contents(session, dropped)
        if any(
            changed_since_pinned(current[source].content_hash, now.get(source))
            for source in dropped
        ):
            # The summary predates a source it no longer names: it stays possibly stale.
            item.stale_since = func.coalesce(MemoryItem.stale_since, func.now())
        await session.execute(
            delete(MemoryDerivation).where(
                MemoryDerivation.item_id == item.id, MemoryDerivation.source_id.in_(dropped)
            )
        )
    written = await written_at(session, item.id)
    added = [source for source in ids if source not in current]
    changed = (
        set(
            await session.scalars(
                select(MemoryItem.id).where(MemoryItem.id.in_(added), changed_at() > written)
            )
        )
        if added
        else set()
    )
    for source in added:
        linked = wanted[source].item
        session.add(
            MemoryDerivation(
                item_id=item.id,
                source_id=source,
                content_hash=CHANGED if source in changed else linked.content_hash,
                created_by_id=principal.user_id,
                created_by_agent=agent,
            )
        )
    await session.flush()


async def keep_unmirrored(session: AsyncSession, item_id: uuid.UUID) -> bool:
    """The mirror of a page leaves the memory (its page is trashed or purged) with a new text
    of the page stored and never taken in: the summaries written from it keep that change,
    as if it had been mirrored. Returns whether there was one."""
    now = (await contents(session, [item_id])).get(item_id)
    if now is None or now[1] is None:
        return False
    for link in (FactEvidence, MemoryDerivation):
        await session.execute(
            update(link)
            .where(link.source_id == item_id)
            .values(content_hash=CHANGED)
            .execution_options(synchronize_session=False)
        )
    return True


async def sources_removed(session: AsyncSession, source_ids: Collection[uuid.UUID]) -> None:
    """Sources are about to be deleted, with their links: the summaries they changed under
    stay possibly stale (``stale_since``), as when the link is removed. Nothing to do in an
    earlier data migration that purges, before summaries existed."""
    if not source_ids or (
        await session.scalar(select(func.to_regclass(MemoryDerivation.__tablename__))) is None
    ):
        return
    source = aliased(MemoryItem)
    changed = (
        select(MemoryDerivation.item_id)
        .join(source, source.id == MemoryDerivation.source_id)
        .where(
            MemoryDerivation.source_id.in_(source_ids),
            MemoryDerivation.content_hash != source.content_hash,
        )
    )
    await session.execute(
        update(MemoryItem)
        .where(MemoryItem.id.in_(changed), MemoryItem.id.not_in(source_ids))
        .values(stale_since=func.coalesce(MemoryItem.stale_since, func.now()))
        .execution_options(synchronize_session=False)
    )


def changed_at(item: type[MemoryItem] = MemoryItem) -> ColumnElement[datetime]:
    """In SQL, when the content of ``item`` last changed (``content_changed_at``)."""
    return func.coalesce(item.content_changed_at, item.updated_at)


async def written_at(session: AsyncSession, item_id: uuid.UUID) -> datetime:
    """When the text of a summary was written. Before it was kept: when its page last
    changed, or when it was made."""
    return await session.scalar(
        select(
            func.coalesce(
                MemoryItem.written_at, MemoryItem.source_updated_at, MemoryItem.created_at
            )
        ).where(MemoryItem.id == item_id)
    )


def request_redo(item: MemoryItem, principal: Principal, note: str | None, *, agent: bool) -> None:
    """Flag a summary as needing a redo. Flagging again replaces the note."""
    _ensure_summary(item)
    item.redo_requested_at = datetime.now(UTC)
    item.redo_requested_by_id = principal.user_id
    item.redo_requested_by_agent = agent
    item.redo_note = (note or "").strip()[:MAX_NOTE_LENGTH] or None


def clear_redo(item: MemoryItem) -> None:
    item.redo_requested_at = None
    item.redo_requested_by_id = None
    item.redo_requested_by_agent = None
    item.redo_note = None


async def _pin_sources(
    session: AsyncSession, item_id: uuid.UUID, written_at: datetime | None = None
) -> None:
    """Take every source of a page as it is now: the summary no longer predates it. With
    ``written_at``, a source changed after the page was written keeps its older pin."""
    source = aliased(MemoryItem)
    stmt = update(MemoryDerivation).where(
        MemoryDerivation.item_id == item_id, MemoryDerivation.source_id == source.id
    )
    if written_at is not None:
        stmt = stmt.where(changed_at(source) <= written_at)
    await session.execute(
        stmt.values(content_hash=source.content_hash).execution_options(synchronize_session=False)
    )


async def rewritten(
    session: AsyncSession, item: MemoryItem, written_at: datetime | None = None
) -> None:
    """The text of a page mirror changed: it is a new version of the summary.

    A redo asked after ``written_at`` (when the page was written, for a mirror refreshed
    later) is not done by it and stays, and a source changed after it stays possibly stale."""
    await _load(session, item)
    if item.redo_requested_at is not None and (
        written_at is None or written_at >= item.redo_requested_at
    ):
        clear_redo(item)
    if item.stale_since is not None and (written_at is None or written_at >= item.stale_since):
        item.stale_since = None
    await _pin_sources(session, item.id, written_at)
    await session.flush()


async def _pin(
    session: AsyncSession,
    link: type[FactEvidence] | type[MemoryDerivation],
    item_id: uuid.UUID,
    pins: dict[uuid.UUID, str],
) -> None:
    """Pin the sources of a summary to the hashes given: the content they were read with."""
    if not pins:
        return
    table = link.__table__
    owner = table.c.fact_id if link is FactEvidence else table.c.item_id
    await session.execute(
        update(table)
        .where(owner == item_id, table.c.source_id == bindparam("pinned_source"))
        .values(content_hash=bindparam("pinned_hash")),
        [{"pinned_source": source, "pinned_hash": pin} for source, pin in pins.items()],
    )


async def rebase_evidence(
    session: AsyncSession, fact: MemoryItem, pins: dict[uuid.UUID, str] | None = None
) -> None:
    """The text of a fact was written again, or a person confirmed it: it is now set against
    its evidence as it is (``pins``, when it was read before), and a later change of the
    evidence flags it again."""
    if pins is None:
        source = aliased(MemoryItem)
        await session.execute(
            update(FactEvidence)
            .where(FactEvidence.fact_id == fact.id, FactEvidence.source_id == source.id)
            .values(content_hash=source.content_hash)
            .execution_options(synchronize_session=False)
        )
    else:
        await _pin(session, FactEvidence, fact.id, pins)
    fact.evidence_changed = fact.evidence_needs_confirmation
    fact.stale_since = None


async def ensure_revision(
    session: AsyncSession, principal: Principal, item: MemoryItem, revision: str
) -> dict[uuid.UUID, str]:
    """Refuse when the summary is no longer what the caller was shown (``Shown.revision``):
    a redo asked, a source changed, readable or not, or the summary written again since.
    The summary row must be locked. Returns the content hash of each source as checked."""
    found = (await shown(session, principal, [item.id])).get(item.id) or Shown()
    version, current = await _state(session, item.id)
    if replace(found, version=version).revision != revision:
        raise Conflict("The summary changed since it was shown: read it again")
    return current


async def confirm(
    session: AsyncSession,
    item: MemoryItem,
    *,
    principal: Principal | None = None,
    revision: str | None = None,
) -> None:
    """A person confirms the summary as it is, against its sources as they are now. With
    ``revision``, only if it is still what ``principal`` was shown (see :func:`ensure_revision`).

    The caller checks that a person asks (a browser session) who may edit the summary, and
    holds the summary row locked. The sources are not locked: they are pinned to the content
    checked here, so a change made meanwhile still flags the summary once it is committed."""
    _ensure_summary(item)
    if revision is not None:
        assert principal is not None
        pins = await ensure_revision(session, principal, item, revision)
    else:
        _, pins = await _state(session, item.id)
    clear_redo(item)
    item.stale_since = None
    if item.kind is MemoryKind.FACT:
        item.evidence_needs_confirmation = False
        await rebase_evidence(session, item, pins)
    else:
        await _pin(session, MemoryDerivation, item.id, pins)
    await session.flush()
