"""Writing the memory. See the package docstring for the map of this module.

Functions add and flush; the caller commits. A function that takes a
``principal`` checks what that caller may do through ``syna.permissions``; a
function without one is for trusted callers (the connector engine, jobs, the
pages domain), which decided the audience before calling.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    case,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import set_committed_value

from syna import derived, events, permissions
from syna.auth.models import User
from syna.config import get_settings
from syna.db import has_change_writers, matches_ids
from syna.errors import ApiError
from syna.memory import derivations
from syna.memory.access import (
    CONVERSATION_SOURCE_TYPE,
    EDITOR_ROLES,
    ReferenceState,
    audience_size,
    evidence_of,
    get_manageable,
    get_readable,
    reachable,
    read_from_scans,
    readable_items,
)
from syna.memory.content import UNKNOWN_WRITER, Provenance, SourceItem, content_hash
from syna.memory.errors import Conflict, Forbidden, ItemNotFound, RuleViolation
from syna.memory.models import (
    WHITEBOARD_SOURCE_TYPE,
    FactEvidence,
    FactOrigin,
    MemoryItem,
    MemoryItemInputs,
    MemoryKind,
    MemoryReport,
    ReportReason,
    ReportStatus,
    ReviewStatus,
    TrashReason,
)
from syna.memory.types import AudienceChange, ReviewDecision, UpsertOutcome
from syna.pages.models import Page
from syna.permissions import Principal, ProjectAccess, Role
from syna.retention import copies
from syna.whiteboards.models import MirrorState, Whiteboard
from syna.workspaces import hold
from syna.workspaces.models import FactReviewMode, Project
from syna.workspaces.service import ensure_level_exists

__all__ = [
    "EDITABLE_FIELDS",
    "AudienceChange",
    "LevelChange",
    "ReviewDecision",
    "UpsertOutcome",
    "UpsertResult",
    "create_fact",
    "create_file_item",
    "create_note",
    "delete_source_item",
    "ingest",
    "lower_level",
    "mirror_page",
    "preview_level_change",
    "purge_connection_items",
    "purge_expired",
    "purge_item",
    "raise_level",
    "remove_page_mirror",
    "report_item",
    "resolve_report",
    "restore_item",
    "restrict_source_item",
    "review_fact",
    "set_audience",
    "set_extracted_text",
    "set_labels",
    "set_summary",
    "set_verified",
    "sweep_connection",
    "trash_item",
    "update_item",
    "upsert_source_item",
]

INGEST_SOURCE_TYPE = "ingest"
MANUAL_SOURCE_TYPE = "manual"
AUTOMATION_SOURCE_TYPE = "automation"
MCP_SOURCE_TYPE = "mcp"
ASSISTANT_SOURCE_TYPE = "assistant"
PAGE_SOURCE_TYPE = "page"
UPLOAD_SOURCE_TYPE = "upload"

# What an editor may change on an item that is not imported by a connection.
EDITABLE_FIELDS = frozenset({"title", "body", "url", "labels"})
_FACT_TEXT_FIELDS = frozenset({"title", "body"})


# --- Building blocks --------------------------------------------------------


def _record_changer(
    item: MemoryItem, writer: Provenance = UNKNOWN_WRITER, *, agent: bool = False
) -> None:
    item.updated_by_user_id = writer.user_id
    item.updated_by_is_agent = agent or writer.is_agent or writer.token_id is not None
    item.updated_by_client = writer.client_name


_IMPORT_VERBS = frozenset({"create", "update", "trash", "restore", "purge"})


async def _emit(
    session: AsyncSession, verb: str, item: MemoryItem, *, audit: bool = True, **metadata: Any
) -> None:
    """Announce a change to an item. The metadata never carries content.

    What a connection imports, updates and removes outside a request (a sync, a
    webhook, the purge of a removed connection) reaches the subscribers but not
    the audit log: the connections domain audits each run once, with its totals.
    Level and audience changes are always audited.
    """
    await events.emit(
        session,
        f"memory_item.{verb}",
        workspace_id=item.workspace_id,
        target_type="memory_item",
        target_id=item.id,
        metadata={
            "kind": item.kind,
            "project_id": item.project_id,
            "source_type": item.source_type,
            "level_rank": item.level_rank,
            "audience_id": item.audience_id,
            **metadata,
        },
        audit=audit
        and (
            item.connection_id is None
            or verb not in _IMPORT_VERBS
            or events.request_context().user_id is not None
        ),
    )


async def _project(session: AsyncSession, project_id: uuid.UUID) -> Project:
    project = await session.get(Project, project_id)
    if project is None:
        raise ItemNotFound("Project not found")
    return project


async def _project_for_write(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> ProjectAccess:
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    if not await permissions.lock_active_tenancy(session, access.workspace_id, project_id):
        raise ItemNotFound("Project not found")
    return access


async def _user_name(session: AsyncSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return await session.scalar(select(User.name).where(User.id == user_id))


async def _level_for_new_item(
    session: AsyncSession, project: Project, requested: int | None, access: ProjectAccess | None
) -> int:
    """The requested level, or the default of the project; never above the caller's clearance."""
    if requested is None:
        if access is not None and project.default_level_rank > access.clearance_rank:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "The default level of this project is above your clearance: "
                "choose a level within your clearance",
            )
        return project.default_level_rank
    await ensure_level_exists(session, project.workspace_id, requested)
    if access is not None:
        permissions.ensure_can_assign_level(access, requested)
    return requested


def _item_hash(item: MemoryItem) -> str:
    return content_hash(
        item_type=item.item_type,
        title=item.title,
        body=item.body,
        body_format=item.body_format,
        url=item.url,
        author_name=item.author_name,
        author_external_id=item.author_external_id,
        labels=item.labels,
        metadata=item.meta,
        parent_external_id=item.parent_external_id,
    )


def _track_labels(
    item: MemoryItem,
    before: Sequence[str],
    *,
    user_id: uuid.UUID | None = None,
    rule_id: uuid.UUID | None = None,
) -> None:
    """Record who put the labels added since ``before``; the others keep their origin.

    Without an author, or for labels that came with the source, nothing is known.
    """
    origins = {
        label: origin for label, origin in item.label_origins.items() if label in item.labels
    }
    author = (
        {"rule_id": str(rule_id)}
        if rule_id is not None
        else {"user_id": str(user_id)}
        if user_id is not None
        else None
    )
    if author is not None:
        origins.update({label: author for label in item.labels if label not in before})
    if origins != item.label_origins:
        item.label_origins = origins


def _ensure_not_page(item: MemoryItem) -> None:
    if item.kind is MemoryKind.PAGE:
        raise RuleViolation("This item mirrors a page: change the page instead")


def _ensure_not_mirror(item: MemoryItem) -> None:
    """The project, level and audience of what mirrors a conversation are the
    conversation's, changed only through it."""
    _ensure_not_page(item)
    if item.source_type == CONVERSATION_SOURCE_TYPE and item.kind is MemoryKind.SOURCE:
        raise RuleViolation("This item mirrors a conversation: change the conversation instead")


def _ensure_fact(item: MemoryItem) -> None:
    if item.kind is not MemoryKind.FACT:
        raise RuleViolation("Only facts can be reviewed and verified")


async def _derived_facts(
    session: AsyncSession, source_ids: Collection[uuid.UUID]
) -> list[MemoryItem]:
    """The facts that have any of these items as evidence, locked."""
    derived = select(FactEvidence.fact_id).where(matches_ids(FactEvidence.source_id, source_ids))
    return list(
        await session.scalars(
            select(MemoryItem)
            .where(MemoryItem.id.in_(derived))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


async def _refresh_evidence_changed(
    session: AsyncSession, source_ids: Collection[uuid.UUID], writer: Provenance = UNKNOWN_WRITER
) -> None:
    """Flag the facts whose evidence no longer has the content they were derived from."""
    facts = await _derived_facts(session, source_ids)
    if not facts:
        return
    source = aliased(MemoryItem)
    outdated = set(
        await session.scalars(
            select(FactEvidence.fact_id)
            .join(source, source.id == FactEvidence.source_id)
            .where(
                FactEvidence.fact_id.in_([fact.id for fact in facts]),
                FactEvidence.content_hash != source.content_hash,
            )
        )
    )
    # Evidence that changed and was removed since stays a change (``stale_since``) until the
    # fact is rewritten or confirmed: the review queue and safe approval read this flag.
    latched = set(
        await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.id.in_([fact.id for fact in facts]),
                MemoryItem.stale_since.is_not(None),
            )
        )
    )
    for fact in facts:
        changed = fact.evidence_needs_confirmation or fact.id in outdated or fact.id in latched
        if changed != fact.evidence_changed:
            _record_changer(fact, writer)
            fact.evidence_changed = changed
    await session.flush()


async def _descendant_ids(
    session: AsyncSession, root_ids: Collection[uuid.UUID]
) -> list[uuid.UUID]:
    """Every item below the roots in the parent tree, roots excluded."""
    tree = (
        select(MemoryItem.id).where(matches_ids(MemoryItem.parent_id, root_ids)).cte(recursive=True)
    )
    # UNION, not UNION ALL: a source can describe a cycle of parents.
    tree = tree.union(select(MemoryItem.id).where(MemoryItem.parent_id == tree.c.id))
    return [
        item_id for item_id in await session.scalars(select(tree.c.id)) if item_id not in root_ids
    ]


async def _ensure_reachable(
    session: AsyncSession,
    principal: Principal,
    item_ids: Collection[uuid.UUID],
    *conditions: ColumnElement[bool],
) -> None:
    """Refuse to act on items, among those matching ``conditions``, that the caller cannot reach.

    The refusal says nothing about how many there are or what they are.
    """
    if not item_ids:
        return
    scope = permissions.access_scope_cte(principal)
    within_reach = select(MemoryItem.id).join(scope, reachable(principal, scope))
    hidden = await session.scalar(
        select(MemoryItem.id)
        .where(MemoryItem.id.in_(item_ids), MemoryItem.id.not_in(within_reach), *conditions)
        .limit(1)
    )
    if hidden is not None:
        raise Forbidden(
            "This item has replies you cannot access: ask someone who can read them to do this"
        )


def _unverify(fact: MemoryItem) -> None:
    fact.verified = False
    fact.verified_by_id = None
    fact.verified_at = None


# --- Trash, restore and purge -----------------------------------------------


async def _trash(
    session: AsyncSession, item_ids: Collection[uuid.UUID], reason: TrashReason
) -> int:
    """Move items to the trash together with the unverified auto facts derived from them.

    Everything trashed by one call shares the same ``trashed_at``, which is how
    a restore finds what went with an item.
    """
    items = list(
        await session.scalars(
            select(MemoryItem)
            .where(MemoryItem.id.in_(item_ids), MemoryItem.trashed_at.is_(None))
            .with_for_update()
        )
    )
    if not items:
        return 0
    trashed = {item.id for item in items}
    facts = [
        fact
        for fact in await _derived_facts(session, trashed)
        if fact.id not in trashed
        and fact.trashed_at is None
        and fact.origin is FactOrigin.AUTO
        and not fact.verified
    ]
    now = datetime.now(UTC)
    for item in (*items, *facts):
        item.trashed_at = now
        item.trash_reason = reason
    await session.flush()
    for item in items:
        await _emit(session, "trash", item, reason=reason)
    for fact in facts:
        await _emit(session, "trash", fact, reason=reason, cause="evidence_trashed")
    return len(items) + len(facts)


async def _restore(
    session: AsyncSession, item: MemoryItem, writer: Provenance = UNKNOWN_WRITER
) -> None:
    """Take an item out of the trash with its descendants and facts that went with it."""
    tree = [item.id, *await _descendant_ids(session, [item.id])]
    derived = select(FactEvidence.fact_id).where(FactEvidence.source_id.in_(tree))
    batch = list(
        await session.scalars(
            select(MemoryItem)
            .where(
                MemoryItem.trashed_at == item.trashed_at,
                or_(MemoryItem.id.in_(tree), MemoryItem.id.in_(derived)),
            )
            .with_for_update()
        )
    )
    for restored in batch:
        _record_changer(restored, writer)
        restored.trashed_at = None
        restored.trash_reason = None
    await session.flush()
    for restored in batch:
        await _emit(session, "restore", restored)


async def _detach_derived_facts(
    session: AsyncSession,
    source_ids: Collection[uuid.UUID],
    reason: str,
    *,
    keep: Collection[uuid.UUID] = (),
    writer: Provenance = UNKNOWN_WRITER,
) -> int:
    """These items stop being evidence: purge their unverified auto facts, flag the others.

    The facts in ``keep`` keep them as evidence.
    """
    private_evidence = select(MemoryItem.id).where(
        MemoryItem.id.in_(source_ids), MemoryItem.audience_id.is_not(None)
    )
    restricted = set(
        await session.scalars(
            select(FactEvidence.fact_id).where(FactEvidence.source_id.in_(private_evidence))
        )
    )
    doomed = []
    for fact in await _derived_facts(session, source_ids):
        if fact.id in source_ids or fact.id in keep:
            continue
        if (
            reason == "source_withdrawn"
            or fact.id in restricted
            or (fact.origin is FactOrigin.AUTO and not fact.verified)
        ):
            doomed.append(fact.id)
        elif not fact.evidence_lost:
            _record_changer(fact, writer)
            fact.evidence_lost = True
    await session.flush()
    await session.execute(
        delete(FactEvidence).where(
            FactEvidence.source_id.in_(source_ids), FactEvidence.fact_id.not_in(list(keep))
        )
    )
    return await _delete(session, doomed, reason)


async def _delete(session: AsyncSession, item_ids: Collection[uuid.UUID], reason: str) -> int:
    items = list(await session.scalars(select(MemoryItem).where(MemoryItem.id.in_(item_ids))))
    for item in items:
        await _emit(session, "purge", item, reason=reason)
    # Facts go with what they were found in, notes with what they were written from. A mirror
    # is a copy already: its page or its messages are kept.
    kept = defaultdict(list)
    for item in items:
        if item.kind is MemoryKind.FACT or (
            item.kind is MemoryKind.SOURCE and reason == "source_withdrawn"
        ):
            kept[item.workspace_id].append(item.id)
    for workspace_id, ids in kept.items():
        await copies.keep(session, workspace_id, (MemoryItem, MemoryItem.id.in_(ids)))
    await derivations.sources_removed(session, item_ids)
    await session.execute(delete(MemoryItem).where(MemoryItem.id.in_(item_ids)))
    return len(items)


async def _purge(
    session: AsyncSession,
    item_ids: Collection[uuid.UUID],
    reason: str,
    writer: Provenance = UNKNOWN_WRITER,
) -> int:
    """Delete items for good, with what was derived from them. Returns how many rows went."""
    item_ids = set(item_ids)
    if not item_ids:
        return 0
    facts = await _detach_derived_facts(
        session,
        item_ids,
        reason if reason == "source_withdrawn" else "evidence_purged",
        writer=writer,
    )
    return facts + await _delete(session, item_ids, reason)


async def trash_item(session: AsyncSession, principal: Principal, item_id: uuid.UUID) -> MemoryItem:
    """Move an item to the trash, with its replies and the unverified auto facts derived from it.

    Requires the editor role. Manual and verified facts stay: they are flagged
    only when their evidence is purged.
    """
    item, _ = await get_manageable(session, principal, item_id)
    _ensure_not_page(item)
    descendants = await _descendant_ids(session, [item.id])
    await _ensure_reachable(session, principal, descendants, MemoryItem.trashed_at.is_(None))
    await _trash(session, [item.id, *descendants], TrashReason.USER)
    return item


async def restore_item(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID
) -> MemoryItem:
    """Take an item out of the trash with everything that went there with it (editor role)."""
    item, _ = await get_manageable(session, principal, item_id, trashed=True)
    _ensure_not_page(item)
    descendants = await _descendant_ids(session, [item.id])
    await _ensure_reachable(
        session, principal, descendants, MemoryItem.trashed_at == item.trashed_at
    )
    await _restore(session, item, Provenance.of(principal))
    return item


async def purge_item(session: AsyncSession, item_id: uuid.UUID, *, reason: str = "manual") -> int:
    """Delete an item for good, whether or not it is in the trash, with its descendants.

    Auto facts derived from what is purged go too, unless verified; manual and
    verified facts stay and are flagged ``evidence_lost``. Returns the number of
    rows removed.
    """
    return await _purge(session, [item_id, *await _descendant_ids(session, [item_id])], reason)


async def purge_expired(
    session: AsyncSession, *, now: datetime | None = None, limit: int = 1000
) -> int:
    """Purge what has been in the trash longer than ``SYNA_TRASH_RETENTION_DAYS``.

    Run daily by the task ``memory.purge_trash``; the caller commits. At most
    ``limit`` trashed items are purged per call; call again while it returns
    that many or more.
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(days=get_settings().trash_retention_days)
    expired = await session.scalars(
        select(MemoryItem.id)
        .where(
            MemoryItem.trashed_at < cutoff,
            permissions.active_project(MemoryItem.project_id),
            hold.not_held(MemoryItem.workspace_id),
        )
        .order_by(MemoryItem.trashed_at)
        .limit(limit)
    )
    return await _purge(session, list(expired), "expired")


# --- Source items: connectors and the ingest API ----------------------------


@dataclass(frozen=True, slots=True)
class UpsertResult:
    item: MemoryItem
    outcome: UpsertOutcome


def _source_hash(item: SourceItem) -> str:
    return content_hash(
        item_type=item.type,
        title=item.title,
        body=item.body,
        body_format=item.body_format,
        url=item.url,
        author_name=item.author.name if item.author else None,
        author_external_id=item.author.external_id if item.author else None,
        labels=item.labels,
        metadata=item.metadata,
        parent_external_id=item.parent_external_id,
    )


async def _find_source(
    session: AsyncSession, match: Sequence[ColumnElement[bool]]
) -> MemoryItem | None:
    return await session.scalar(select(MemoryItem).where(*match).with_for_update())


async def _resolve_parent(
    session: AsyncSession,
    connection_id: uuid.UUID | None,
    project_id: uuid.UUID,
    external_id: str | None,
) -> uuid.UUID | None:
    if connection_id is None or external_id is None:
        return None
    return await session.scalar(
        select(MemoryItem.id).where(
            MemoryItem.connection_id == connection_id,
            MemoryItem.external_id == external_id,
            MemoryItem.project_id == project_id,
        )
    )


async def _insert_source(
    session: AsyncSession,
    *,
    project: Project,
    level_rank: int,
    source_type: str,
    connection_id: uuid.UUID | None,
    item: SourceItem,
    provenance: Provenance,
    seen_at: datetime | None,
    match: Sequence[ColumnElement[bool]] | None,
    audience_id: uuid.UUID | None = None,
) -> MemoryItem | None:
    """Insert the item; None when another transaction stored what ``match`` finds first."""
    row = MemoryItem(
        kind=MemoryKind.SOURCE,
        workspace_id=project.workspace_id,
        project_id=project.id,
        level_rank=level_rank,
        audience_id=audience_id,
        source_type=source_type,
        connection_id=connection_id,
        external_id=item.external_id,
        url=item.url,
        item_type=item.type,
        title=item.title,
        body=item.body,
        body_format=item.body_format,
        author_name=item.author.name if item.author else None,
        author_external_id=item.author.external_id if item.author else None,
        labels=list(item.labels),
        meta=item.metadata,
        occurred_at=item.created_at or item.updated_at or datetime.now(UTC),
        source_created_at=item.created_at,
        source_updated_at=item.updated_at,
        content_hash=_source_hash(item),
        last_seen_at=seen_at,
        parent_id=await _resolve_parent(
            session, connection_id, project.id, item.parent_external_id
        ),
        parent_external_id=item.parent_external_id,
        created_by_user_id=provenance.user_id,
        created_by_token_id=provenance.token_id,
        client_name=provenance.client_name,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        if match is None or await _find_source(session, match) is None:
            raise
        return None
    if connection_id is not None:
        # Children that arrived first were waiting for this parent.
        await session.execute(
            update(MemoryItem)
            .where(
                MemoryItem.connection_id == connection_id,
                MemoryItem.parent_external_id == item.external_id,
                MemoryItem.parent_id.is_(None),
                MemoryItem.project_id == project.id,
                MemoryItem.id != row.id,
            )
            .values(parent_id=row.id, updated_at=MemoryItem.updated_at)
            .execution_options(synchronize_session=False)
        )
    await _emit(session, "create", row, item_type=row.item_type)
    return row


async def _update_source(
    session: AsyncSession,
    existing: MemoryItem,
    item: SourceItem,
    seen_at: datetime | None,
    writer: Provenance,
) -> UpsertOutcome:
    if seen_at is not None:
        # Not a change of the item: leave its updated_at alone.
        await session.execute(
            update(MemoryItem)
            .where(MemoryItem.id == existing.id)
            .values(last_seen_at=seen_at, updated_at=MemoryItem.updated_at)
            .execution_options(synchronize_session=False)
        )
        set_committed_value(existing, "last_seen_at", seen_at)
    if (
        item.updated_at is not None
        and existing.source_updated_at is not None
        and item.updated_at < existing.source_updated_at
    ):
        return UpsertOutcome.STALE

    outcome = UpsertOutcome.UNCHANGED
    creation_time_changed = (
        item.created_at is not None and item.created_at != existing.source_created_at
    )
    new_hash = _source_hash(item)
    if creation_time_changed or new_hash != existing.content_hash:
        _record_changer(existing, writer)
    if creation_time_changed:
        existing.source_created_at = item.created_at
        existing.occurred_at = item.created_at
    if new_hash != existing.content_hash:
        outcome = UpsertOutcome.UPDATED
        if item.parent_external_id != existing.parent_external_id:
            existing.parent_external_id = item.parent_external_id
            existing.parent_id = await _resolve_parent(
                session, existing.connection_id, existing.project_id, item.parent_external_id
            )
        existing.url = item.url
        existing.item_type = item.type
        existing.title = item.title
        existing.body = item.body
        existing.body_format = item.body_format
        existing.author_name = item.author.name if item.author else None
        existing.author_external_id = item.author.external_id if item.author else None
        existing.labels = list(item.labels)
        # The source's labels replace what was put there since.
        existing.label_origins = {}
        existing.meta = item.metadata
        existing.content_hash = new_hash
    if item.updated_at is not None and item.updated_at != existing.source_updated_at:
        if outcome is UpsertOutcome.UNCHANGED and not creation_time_changed:
            # Keep the latest upstream watermark without publishing a content change.
            await session.execute(
                update(MemoryItem)
                .where(MemoryItem.id == existing.id)
                .values(source_updated_at=item.updated_at, updated_at=MemoryItem.updated_at)
                .execution_options(synchronize_session=False)
            )
            set_committed_value(existing, "source_updated_at", item.updated_at)
        else:
            existing.source_updated_at = item.updated_at
    await session.flush()
    if existing.trash_reason is TrashReason.SOURCE:
        # The source has it again: the deletion that trashed it is undone.
        await _restore(session, existing, writer)
    if outcome is UpsertOutcome.UPDATED:
        await _refresh_evidence_changed(session, [existing.id], writer)
        if existing.trashed_at is None:
            await _emit(session, "update", existing, changed=["content"])
    return outcome


async def upsert_source_item(
    session: AsyncSession,
    *,
    connection_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    source_type: str,
    item: SourceItem,
    provenance: Provenance | None = None,
    seen_at: datetime | None = None,
    audience_id: uuid.UUID | None = None,
) -> UpsertResult:
    """Create or update the item of a connection with this external id. Idempotent.

    ``project_id``, ``level_rank`` and ``audience_id`` (who may read what the
    caller imports; the audience is for private channels and conversations)
    apply when the item is created. An existing item keeps its project, level
    and audience: an import never moves content, changes a level or opens a
    private item. :func:`set_audience` is the explicit way to change the last.

    * An update whose ``updated_at`` is older than the stored one is ignored
      (``STALE``); the same content is detected by hash (``UNCHANGED``) and emits
      nothing.
    * ``parent_external_id`` is resolved inside the connection. A parent that
      arrives later adopts its children; one that never arrives leaves them
      without a parent.
    * A changed item flags the facts derived from it (``evidence_changed``).
    * An item trashed because the source deleted it comes back when the source
      emits it again; one trashed by a person is updated but stays in the trash.
    * ``seen_at`` (default now) is stored for :func:`sweep_connection`.
    """
    if item.external_id is None:
        raise ValueError("An item of a connection needs an external id")
    seen_at = seen_at or datetime.now(UTC)
    match = (MemoryItem.connection_id == connection_id, MemoryItem.external_id == item.external_id)
    existing = await _find_source(session, match)
    if existing is None:
        created = await _insert_source(
            session,
            project=await _project(session, project_id),
            level_rank=level_rank,
            source_type=source_type,
            connection_id=connection_id,
            item=item,
            provenance=provenance or Provenance(),
            seen_at=seen_at,
            match=match,
            audience_id=audience_id,
        )
        if created is not None:
            return UpsertResult(created, UpsertOutcome.CREATED)
        existing = await _find_source(session, match)
    return UpsertResult(
        existing, await _update_source(session, existing, item, seen_at, provenance or Provenance())
    )


async def delete_source_item(
    session: AsyncSession,
    *,
    connection_id: uuid.UUID,
    external_id: str,
    purge: bool = False,
    prefix: bool = False,
    reason: str = "source_deleted",
    writer: Provenance = UNKNOWN_WRITER,
) -> int:
    """The source deleted an item: remove it with its descendants (by parent).

    The children of a parent that was never stored (a channel, a page the
    connection does not import) go too: they name it as ``parent_external_id``.
    With ``prefix``, every item whose external id (or missing parent's) starts
    with ``external_id`` is removed that way. By default they move to the
    trash, where they are hidden from every reader and purged after the
    retention; ``purge=True`` deletes them at once. Returns the number of rows
    affected, 0 when the external id is unknown.
    """
    if prefix:
        own = MemoryItem.external_id.startswith(external_id, autoescape=True)
        parent = MemoryItem.parent_external_id.startswith(external_id, autoescape=True)
    else:
        own = MemoryItem.external_id == external_id
        parent = MemoryItem.parent_external_id == external_id
    roots = list(
        await session.scalars(
            select(MemoryItem.id)
            .where(
                MemoryItem.connection_id == connection_id,
                or_(own, and_(parent, MemoryItem.parent_id.is_(None))),
            )
            .with_for_update()
        )
    )
    if not roots:
        return 0
    item_ids = [*roots, *await _descendant_ids(session, roots)]
    if purge:
        return await _purge(session, item_ids, reason, writer)
    return await _trash(session, item_ids, TrashReason.SOURCE)


async def purge_source_items(
    session: AsyncSession,
    *,
    connection_id: uuid.UUID,
    external_ids: Collection[str],
    reason: str,
    writer: Provenance = UNKNOWN_WRITER,
) -> int:
    """:func:`delete_source_item` with ``purge``, for several items without children."""
    items = await session.scalars(
        select(MemoryItem.id)
        .where(
            MemoryItem.connection_id == connection_id,
            MemoryItem.external_id.in_(external_ids),
        )
        .with_for_update()
    )
    return await _purge(session, list(items), reason, writer)


async def sweep_connection(
    session: AsyncSession, *, connection_id: uuid.UUID, seen_before: datetime, purge: bool = False
) -> int:
    """After a full sync: remove the items of the connection the run did not emit.

    ``seen_before`` is the time the run started, read from the same clock as
    the ``seen_at`` of its upserts. Items upserted since then (by the run or by
    a webhook) are kept. Removal is the one of :func:`delete_source_item`,
    without descendants: a reply the run emitted stays.
    """
    unseen = list(
        await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.connection_id == connection_id,
                MemoryItem.trashed_at.is_(None),
                or_(MemoryItem.last_seen_at.is_(None), MemoryItem.last_seen_at < seen_before),
            )
        )
    )
    if purge:
        return await _purge(session, unseen, "source_deleted")
    return await _trash(session, unseen, TrashReason.SOURCE)


async def purge_connection_items(
    session: AsyncSession, connection_id: uuid.UUID, *, writer: Provenance = UNKNOWN_WRITER
) -> int:
    """Delete for good everything a connection imported (removing a connection with purge)."""
    imported = await session.scalars(
        select(MemoryItem.id).where(MemoryItem.connection_id == connection_id)
    )
    return await _purge(session, list(imported), "connection_removed", writer)


async def restrict_source_item(
    session: AsyncSession,
    item_id: uuid.UUID,
    level_rank: int,
    *,
    writer: Provenance = UNKNOWN_WRITER,
) -> bool:
    """The source now restricts an imported item: raise it to ``level_rank``.

    For the connector engine. It only ever raises (lowering stays with
    :func:`lower_level`); the facts derived from the item are raised with it.
    Returns whether the level changed.
    """
    item = await session.get(MemoryItem, item_id, with_for_update=True)
    if item is None or item.level_rank >= level_rank:
        return False
    _record_changer(item, writer)
    previous, item.level_rank = item.level_rank, level_rank
    await session.flush()
    await _emit(
        session, "raise_level", item, **{"from": previous, "to": level_rank}, cause="source"
    )
    await _raise_derived_facts(session, item, writer)
    return True


async def ingest(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    item: SourceItem,
    level_rank: int | None = None,
    client_name: str | None = None,
) -> UpsertResult:
    """Store text pushed by a caller as a source item with their provenance (editor role).

    The level defaults to the project's and is never above the caller's
    clearance. With an ``external_id`` the call is idempotent per project and
    writer: repeating it updates the item they ingested before, whose level is
    left as it is.
    """
    access = await _project_for_write(session, principal, project_id)
    project = await _project(session, project_id)
    match = (
        MemoryItem.kind == MemoryKind.SOURCE,
        MemoryItem.connection_id.is_(None),
        MemoryItem.project_id == project_id,
        MemoryItem.source_type == INGEST_SOURCE_TYPE,
        MemoryItem.created_by_user_id == principal.user_id,
        MemoryItem.external_id == item.external_id,
    )
    existing = await _find_source(session, match) if item.external_id is not None else None
    if existing is None:
        created = await _insert_source(
            session,
            project=project,
            level_rank=await _level_for_new_item(session, project, level_rank, access),
            source_type=INGEST_SOURCE_TYPE,
            connection_id=None,
            item=item,
            provenance=Provenance.of(principal, client_name),
            seen_at=None,
            match=match if item.external_id is not None else None,
        )
        if created is not None:
            return UpsertResult(created, UpsertOutcome.CREATED)
        existing = await _find_source(session, match)
    try:
        await get_manageable(
            session, principal, existing.id, trashed=existing.trashed_at is not None
        )
    except ItemNotFound:
        # Their own item, above what this credential can reach (a token with a level limit).
        raise Conflict("This external id belongs to an item this credential cannot reach") from None
    return UpsertResult(
        existing,
        await _update_source(session, existing, item, None, Provenance.of(principal, client_name)),
    )


# --- Notes and edits --------------------------------------------------------


async def create_note(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    title: str | None,
    body: str,
    level_rank: int | None = None,
    url: str | None = None,
    labels: Sequence[str] = (),
    client_name: str | None = None,
    source_type: str = MANUAL_SOURCE_TYPE,
) -> MemoryItem:
    """A note: a source item of type ``note`` (editor role).

    ``source_type`` says how it was written: ``manual`` by hand, ``mcp`` by an agent.
    """
    access = await _project_for_write(session, principal, project_id)
    project = await _project(session, project_id)
    note = MemoryItem(
        kind=MemoryKind.SOURCE,
        workspace_id=project.workspace_id,
        project_id=project.id,
        level_rank=await _level_for_new_item(session, project, level_rank, access),
        source_type=source_type,
        item_type="note",
        title=title,
        body=body,
        body_format="markdown",
        url=url,
        labels=list(labels),
        label_origins={label: {"user_id": str(principal.user_id)} for label in labels},
        meta={},
        author_name=await _user_name(session, principal.user_id),
        author_user_id=principal.user_id,
        created_by_user_id=principal.user_id,
        created_by_token_id=principal.token_id,
        client_name=client_name,
    )
    note.content_hash = _item_hash(note)
    session.add(note)
    await session.flush()
    await _emit(session, "create", note, item_type=note.item_type)
    return note


async def create_file_item(
    session: AsyncSession,
    principal: Principal,
    *,
    project_id: uuid.UUID,
    title: str,
    level_rank: int | None = None,
    metadata: Mapping[str, Any] | None = None,
    client_name: str | None = None,
) -> MemoryItem:
    """An uploaded file: a source item of type ``file`` (editor role).

    Its body is empty until :func:`set_extracted_text` stores the text of the file.
    """
    access = await permissions.require_project_access(session, principal, project_id, Role.EDITOR)
    project = await _project(session, project_id)
    item = MemoryItem(
        kind=MemoryKind.SOURCE,
        workspace_id=project.workspace_id,
        project_id=project.id,
        level_rank=await _level_for_new_item(session, project, level_rank, access),
        source_type=UPLOAD_SOURCE_TYPE,
        item_type="file",
        title=title,
        body="",
        body_format="text",
        labels=[],
        meta=dict(metadata or {}),
        author_name=await _user_name(session, principal.user_id),
        author_user_id=principal.user_id,
        created_by_user_id=principal.user_id,
        created_by_token_id=principal.token_id,
        client_name=client_name,
    )
    item.content_hash = _item_hash(item)
    session.add(item)
    await session.flush()
    await _emit(session, "create", item, item_type=item.item_type)
    return item


async def set_extracted_text(
    session: AsyncSession,
    item_id: uuid.UUID,
    body: str,
    *,
    body_format: str = "text",
    complete: bool = True,
    waited: bool = False,
    announce: bool = False,
) -> MemoryItem:
    """Store the text extracted from the file of an item, for the extraction job.

    The text is untrusted content like any import. A change flags the facts
    derived from the item and emits ``memory_item.update``. While its scanned pages are still
    being read the text is not ``complete``, and the rules wait for the rest: ``announce`` it
    also when nothing was added. ``waited``: the batches of the rules left the item out until
    now, and must find it after the place they reached.
    """
    item = await session.get(MemoryItem, item_id, with_for_update=True)
    if item is None:
        raise ItemNotFound()
    if waited and complete:
        item.updated_at = func.now()
    if (item.body, item.body_format) == (body, body_format) and not announce:
        return item
    _record_changer(item)
    item.body, item.body_format = body, body_format
    item.content_hash = _item_hash(item)
    await session.flush()
    await _refresh_evidence_changed(session, [item.id])
    waiting = {} if complete else {"incomplete": True}
    await _emit(session, "update", item, changed=["content"], **waiting)
    return item


async def _rebase_rewritten_fact(
    session: AsyncSession, item: MemoryItem, changed: Collection[str]
) -> None:
    """A fact whose body was written again is set against its evidence as it is now."""
    if item.kind is MemoryKind.FACT and "body" in changed:
        item.written_at = func.now()
        item.audience_held = False
        await derivations.rebase_evidence(session, item)


def _apply_edit(item: MemoryItem, changes: Mapping[str, Any], principal: Principal) -> list[str]:
    """Set the changed fields; an edited fact is no longer the text someone verified."""
    unknown = changes.keys() - EDITABLE_FIELDS
    if unknown:
        raise ValueError(f"Not editable: {sorted(unknown)}")
    changed = [field for field, value in changes.items() if getattr(item, field) != value]
    for field in changed:
        setattr(item, field, changes[field])
    if item.kind is MemoryKind.FACT and (text_fields := _FACT_TEXT_FIELDS.intersection(changed)):
        author = {"user_id": str(principal.user_id)}
        if principal.token_id is not None:
            author["token_id"] = str(principal.token_id)
        item.fact_text_authors = item.fact_text_authors | dict.fromkeys(text_fields, author)
    if item.kind is MemoryKind.FACT and "body" in changed:
        # Rewritten: a redo asked of the earlier text is done. A new title is not a rewrite.
        derivations.clear_redo(item)
    if changed:
        item.content_hash = _item_hash(item)
        if item.verified:
            _unverify(item)
    return changed


async def update_item(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, changes: Mapping[str, Any]
) -> MemoryItem:
    """Edit a note, an ingested item or a fact (editor role). Keys: :data:`EDITABLE_FIELDS`.

    Items imported by a connection are changed in their source, page mirrors
    through their page. Editing a verified fact clears its verification; editing
    evidence flags the facts derived from it. In a queue project, token edits to
    the text of an approved fact send it back for review.
    """
    item, _ = await get_manageable(session, principal, item_id)
    _ensure_not_page(item)
    if item.connection_id is not None:
        raise RuleViolation("This item is imported by a connection: change it in its source")
    before = list(item.labels)
    changed = _apply_edit(item, changes, principal)
    if (
        principal.token_id is not None
        and item.review_status is ReviewStatus.APPROVED
        and not _FACT_TEXT_FIELDS.isdisjoint(changed)
        and (
            (await _project(session, item.project_id)).fact_review_mode is FactReviewMode.QUEUE
            or await _taken_from_scan(session, item.id)
        )
    ):
        item.review_status = ReviewStatus.PENDING
        changed.append("review_status")
    if "labels" in changed:
        _track_labels(item, before, user_id=principal.user_id)
    await _rebase_rewritten_fact(session, item, changed)
    if changed:
        writer = Provenance.of(principal)
        _record_changer(item, writer)
        await session.flush()
        await _refresh_evidence_changed(session, [item.id], writer)
        await _emit(session, "update", item, changed=changed)
    return item


async def set_summary(
    session: AsyncSession, item_id: uuid.UUID, summary: str | None, *, of: str | None = None
) -> MemoryItem:
    """Store the summary of an item. It lives on the item, so it has its project and level.
    ``of``: the content hash the item had when it was read to write it."""
    item = await session.get(MemoryItem, item_id, with_for_update=True)
    if item is None:
        raise ItemNotFound()
    if item.summary != summary:
        _record_changer(item, agent=True)
        item.summary = summary
        await session.flush()
        await _emit(session, "update", item, changed=["summary"])
    # Apart: that the same words hold for a new text is not a change of the item.
    await session.execute(
        update(MemoryItem)
        .where(MemoryItem.id == item_id, MemoryItem.summary_of.is_distinct_from(of))
        .values(summary_of=of, updated_at=MemoryItem.updated_at)
        .execution_options(synchronize_session=False)
    )
    return item


async def set_labels(
    session: AsyncSession,
    item_id: uuid.UUID,
    *,
    add: Iterable[str],
    remove: Iterable[str] = (),
    rule_id: uuid.UUID | None = None,
) -> MemoryItem:
    """Labels an automation assigns: they live on the item, with its project, level and audience.

    ``rule_id`` is the rule that puts the labels there, shown with them.

    The content hash is left alone: the labels are not what the source says, so
    a sync of an unchanged item keeps them and facts derived from the item are
    not flagged. The next change of the item in its source replaces them.
    """
    # The rule loaded this item before calling its model. Read the latest labels under the lock.
    item = await session.get(MemoryItem, item_id, with_for_update=True, populate_existing=True)
    if item is None:
        raise ItemNotFound()
    removed = set(remove) - set(add)
    labels = [label for label in item.labels if label not in removed]
    labels += [label for label in dict.fromkeys(add) if label not in labels]
    if labels != item.labels:
        before = item.labels
        _record_changer(item, agent=True)
        item.labels = labels
        _track_labels(item, before, rule_id=rule_id)
        await session.flush()
        await _emit(session, "update", item, changed=["labels"])
    return item


# --- Facts ------------------------------------------------------------------


async def _load_evidence(
    session: AsyncSession, principal: Principal | None, evidence_ids: Collection[uuid.UUID]
) -> list[MemoryItem]:
    """The evidence, locked against a concurrent level change. All of it must be reachable."""
    if not evidence_ids:
        return []
    if principal is None:
        stmt = select(MemoryItem).where(MemoryItem.trashed_at.is_(None))
    else:
        stmt = readable_items(principal)
    evidence = list(
        await session.scalars(
            stmt.where(MemoryItem.id.in_(evidence_ids)).with_for_update(read=True, of=MemoryItem)
        )
    )
    if len(evidence) != len(evidence_ids):
        raise ItemNotFound("Evidence not found")
    if any(item.kind is MemoryKind.FACT for item in evidence):
        raise RuleViolation("A fact cannot be the evidence of another fact")
    return evidence


async def _taken_from_scan(session: AsyncSession, fact_id: uuid.UUID) -> bool:
    evidence = select(FactEvidence.source_id).where(FactEvidence.fact_id == fact_id)
    return bool(await read_from_scans(session, await session.scalars(evidence)))


async def create_fact(
    session: AsyncSession,
    principal: Principal | None,
    *,
    body: str,
    title: str | None = None,
    evidence_ids: Iterable[uuid.UUID] = (),
    project_id: uuid.UUID | None = None,
    level_rank: int | None = None,
    origin: FactOrigin = FactOrigin.MANUAL,
    source_type: str | None = None,
    labels: Sequence[str] = (),
    metadata: Mapping[str, Any] | None = None,
    client_name: str | None = None,
) -> MemoryItem:
    """Create a fact under the derived-content rule.

    * The fact lives in the project of its evidence (source or page items).
      Evidence from different projects is refused, and so is a ``project_id``
      that is not the one of the evidence. Without evidence, ``project_id`` is
      required.
    * Its level is the highest among the evidence. ``level_rank`` may raise it,
      never lower it. Without evidence it defaults to the project's.
    * It takes the audience of its evidence: restricted evidence makes a fact
      for the same audience only. Evidence of two different audiences is refused.
    * A manual fact from a browser session is saved approved. Token-authored
      facts and facts with ``origin=AUTO`` follow the project's review mode:
      approved in ``auto``, pending in ``queue``. Those taken from a scan are
      always pending: a misread digit is seen only by a person.

    With a ``principal`` the caller must be an editor of the project, read all
    the evidence and stay within their clearance; the fact records their
    provenance (pass the MCP client as ``client_name``). ``principal=None`` is
    for automations, which can only write ``AUTO`` facts.
    """
    if principal is None and origin is FactOrigin.MANUAL:
        raise ValueError("A manual fact needs the principal who wrote it")
    ids = set(evidence_ids)
    if principal is not None:
        # Lock the tenancy before the evidence so a fact cannot be added to the
        # source while its memory and the evidence edges are moving.
        locked_project = project_id
        if locked_project is None and ids:
            locked_project = await session.scalar(
                readable_items(principal)
                .with_only_columns(MemoryItem.project_id)
                .where(MemoryItem.id.in_(ids))
                .limit(1)
            )
        if locked_project is not None:
            await _project_for_write(session, principal, locked_project)
    evidence = await _load_evidence(session, principal, ids)
    projects = {item.project_id for item in evidence}
    if len(projects) > 1:
        raise RuleViolation("The evidence of a fact must belong to one project")
    if project_id is not None and projects and projects != {project_id}:
        raise RuleViolation("A fact lives in the project of its evidence")
    if project_id is None and not projects:
        raise RuleViolation("A fact without evidence needs a project")
    project_id = project_id or projects.pop()
    audiences = {item.audience_id for item in evidence} - {None}
    if len(audiences) > 1:
        raise RuleViolation("The evidence of a fact must belong to one audience")
    audience_id = audiences.pop() if audiences else None

    access = None
    if principal is not None:
        access = await permissions.require_project_access(
            session, principal, project_id, Role.EDITOR
        )
    project = await _project(session, project_id)
    if evidence:
        floor = max(item.level_rank for item in evidence)
        if level_rank is not None and level_rank < floor:
            raise RuleViolation("A fact cannot have a level below its evidence")
        level_rank = await _level_for_new_item(
            session, project, floor if level_rank is None else level_rank, access
        )
    else:
        level_rank = await _level_for_new_item(session, project, level_rank, access)

    if source_type is None:
        source_type = MANUAL_SOURCE_TYPE if origin is FactOrigin.MANUAL else AUTOMATION_SOURCE_TYPE
    written_by_hand = (
        principal is not None and principal.token_id is None and origin is FactOrigin.MANUAL
    )
    if not written_by_hand:
        origin = FactOrigin.AUTO
    if written_by_hand or (
        project.fact_review_mode is FactReviewMode.AUTO and not await read_from_scans(session, ids)
    ):
        review_status = ReviewStatus.APPROVED
    else:
        review_status = ReviewStatus.PENDING
    fact = MemoryItem(
        kind=MemoryKind.FACT,
        workspace_id=project.workspace_id,
        project_id=project.id,
        level_rank=level_rank,
        audience_id=audience_id,
        source_type=source_type,
        item_type="fact",
        title=title,
        body=body,
        body_format="markdown",
        labels=list(labels),
        label_origins=(
            {label: {"user_id": str(principal.user_id)} for label in labels} if principal else {}
        ),
        meta=dict(metadata or {}),
        author_name=await _user_name(session, principal.user_id) if written_by_hand else None,
        author_user_id=principal.user_id if written_by_hand else None,
        created_by_user_id=principal.user_id if principal else None,
        created_by_token_id=principal.token_id if principal else None,
        client_name=client_name,
        origin=origin,
        review_status=review_status,
    )
    fact.content_hash = _item_hash(fact)
    session.add(fact)
    await session.flush()
    session.add_all(
        FactEvidence(
            project_id=project.id,
            fact_id=fact.id,
            source_id=item.id,
            content_hash=item.content_hash,
        )
        for item in evidence
    )
    if evidence:
        indirect = list(
            await session.scalars(
                select(derived.item_inputs.c.input_id)
                .where(derived.item_inputs.c.item_id.in_([item.id for item in evidence]))
                .distinct()
            )
        )
        if indirect:
            session.add(MemoryItemInputs(id=fact.id, input_ids=indirect))
    await session.flush()
    await _emit(
        session,
        "create",
        fact,
        item_type=fact.item_type,
        origin=origin,
        review_status=review_status,
    )
    return fact


async def set_evidence(
    session: AsyncSession,
    principal: Principal,
    fact_id: uuid.UUID,
    evidence_ids: Sequence[uuid.UUID],
    *,
    revision: str | None = None,
) -> MemoryItem:
    """Correct what a fact was derived from: its evidence (the caller must edit the fact).

    The rules of a new fact hold for every item added: a source or a page the caller reads,
    in the project of the fact, of no other audience than the fact's and at or below its
    level, so that the fact never becomes readable by more people than its evidence.
    Evidence the caller cannot read stays as it is. Removing an item that changed after the
    fact was written leaves the fact flagged, and so does adding one: only a rewrite or a
    person's confirmation clears it. With ``revision``, only if the fact is still what the
    caller was shown (:func:`derivations.ensure_revision`). The fact keeps the audience of
    evidence removed from it, also when what it still names changes audience
    (:func:`set_audience`). Returns the fact.

    The project of the fact is locked first, as trashing a page locks it before its mirror,
    then the evidence wanted before the fact, as a change of a source locks it before the
    facts derived from it: none waits for another while holding what it needs.
    """
    ids = list(dict.fromkeys(evidence_ids))
    if fact_id in ids:
        raise RuleViolation("A fact cannot be its own evidence")
    if len(ids) > derivations.MAX_SOURCES:
        raise RuleViolation(f"A fact can have at most {derivations.MAX_SOURCES} items as evidence")
    scope = permissions.access_scope_cte(principal)
    project_id = await session.scalar(
        select(MemoryItem.project_id)
        .join(scope, reachable(principal, scope))
        .where(MemoryItem.id == fact_id)
    )
    if project_id is None:
        raise ItemNotFound()
    access = await _project_for_write(session, principal, project_id)
    evidence = await _load_evidence(session, principal, ids)
    # Read again under the locks: the access it was checked with may have changed meanwhile.
    fact, _ = await get_manageable(session, principal, fact_id)
    if fact.project_id != project_id:
        raise Conflict("The fact was moved in the meantime: try again")
    if fact.kind is not MemoryKind.FACT:
        raise RuleViolation("Only a fact has evidence")
    if any(item.project_id != fact.project_id for item in evidence):
        raise RuleViolation("The evidence of a fact must belong to its project")
    if any(item.audience_id not in (None, fact.audience_id) for item in evidence):
        raise RuleViolation("The evidence of a fact must belong to its audience")
    if any(item.level_rank > fact.level_rank for item in evidence):
        raise RuleViolation("A fact cannot have a level below its evidence")
    if revision is not None:
        await derivations.ensure_revision(session, principal, fact, revision)
    current = {
        link.source_id: link
        for link in await session.scalars(
            select(FactEvidence).where(FactEvidence.fact_id == fact.id).with_for_update()
        )
    }
    seen = (
        set(
            await session.scalars(
                readable_items(principal)
                .with_only_columns(MemoryItem.id)
                .where(MemoryItem.id.in_(current))
            )
        )
        if current
        else set()
    )
    wanted = {item.id: item for item in evidence}
    dropped = [source for source in current if source not in wanted and source in seen]
    added = [item for item in evidence if item.id not in current]
    if not dropped and not added:
        return fact
    if dropped:
        now = await derivations.contents(session, dropped)
        if any(
            derivations.changed_since_pinned(current[source].content_hash, now.get(source))
            for source in dropped
        ):
            # The fact predates evidence it no longer names: it stays possibly stale, also
            # once what it still names is compared again (``stale_since``).
            fact.evidence_changed = True
            fact.stale_since = func.coalesce(MemoryItem.stale_since, func.now())
        if fact.audience_id is not None and await session.scalar(
            select(MemoryItem.id)
            .where(MemoryItem.id.in_(dropped), MemoryItem.audience_id.is_not(None))
            .limit(1)
        ):
            # Its text still holds what only that audience read (:func:`set_audience`).
            fact.audience_held = True
        await session.execute(
            delete(FactEvidence).where(
                FactEvidence.fact_id == fact.id, FactEvidence.source_id.in_(dropped)
            )
        )
    written = await derivations.written_at(session, fact.id)
    later = (
        set(
            await session.scalars(
                select(MemoryItem.id).where(
                    MemoryItem.id.in_([item.id for item in added]),
                    derivations.changed_at() > written,
                )
            )
        )
        if added
        else set()
    )
    for item in added:
        changed = item.id in later
        session.add(
            FactEvidence(
                project_id=fact.project_id,
                fact_id=fact.id,
                source_id=item.id,
                content_hash=derivations.CHANGED if changed else item.content_hash,
            )
        )
        if changed:
            fact.evidence_changed = True
    if added:
        indirect = set(
            await session.scalars(
                select(derived.item_inputs.c.input_id).where(
                    derived.item_inputs.c.item_id.in_([item.id for item in added])
                )
            )
        )
        if indirect:
            # Inputs are only added: what the fact may have been computed from stays known.
            known = await session.scalar(
                select(MemoryItemInputs.input_ids).where(MemoryItemInputs.id == fact.id)
            )
            inputs = list(dict.fromkeys([*(known or ()), *indirect]))
            statement = insert(MemoryItemInputs).values(id=fact.id, input_ids=inputs)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[MemoryItemInputs.id], set_={"input_ids": inputs}
                )
            )
    if fact.verified:
        _unverify(fact)
    # Who changed the evidence, and when, one entry per writer: as for the text, a token never
    # approves the fact after a change of its own, even one another writer changed again,
    # and a review revision listed before a change no longer approves it.
    author = {"user_id": str(principal.user_id), "at": datetime.now(UTC).isoformat()}
    if principal.token_id is not None:
        author["token_id"] = str(principal.token_id)
    writer = f"evidence:{principal.user_id}:{principal.token_id or ''}"
    fact.fact_text_authors = fact.fact_text_authors | {writer: author}
    project = await _project(session, access.project_id)
    if (
        principal.token_id is not None
        and fact.review_status is ReviewStatus.APPROVED
        and (
            project.fact_review_mode is FactReviewMode.QUEUE
            or await _taken_from_scan(session, fact.id)
        )
    ):
        fact.review_status = ReviewStatus.PENDING
    _record_changer(fact, Provenance.of(principal))
    await session.flush()
    await _emit(session, "update", fact, changed=["evidence"])
    return fact


_UNSET_TITLE: Any = object()


async def review_fact(
    session: AsyncSession,
    principal: Principal,
    fact_id: uuid.UUID,
    decision: ReviewDecision,
    *,
    review_revision: str | None = None,
    safe_only: bool = False,
    agent: bool = False,
    client_name: str | None = None,
    title: str | None = _UNSET_TITLE,
    body: str | None = None,
    expected_updated_at: datetime | None = None,
) -> MemoryItem:
    """Approve or reject a fact (editor role), optionally correcting its text first.

    Only approved facts are readable outside the review inbox. Deciding again
    is allowed: a rejected fact can be approved later and the other way round.
    Token approval requires independence from the fact's creation and text edits.
    """
    fact, _ = await get_manageable(session, principal, fact_id)
    _ensure_fact(fact)
    if expected_updated_at is not None and (
        fact.updated_at != expected_updated_at or fact.review_status is not ReviewStatus.PENDING
    ):
        raise ApiError(
            409, "memory.fact_changed", "The fact changed. Read it again before deciding."
        )
    edits = {}
    if title is not _UNSET_TITLE:
        edits["title"] = title
    if body is not None:
        edits["body"] = body
    if safe_only and (decision is not ReviewDecision.APPROVE or edits):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "fact.safe_approval_requires_approval",
            "Safe approval only accepts approvals without edits.",
        )
    if decision is ReviewDecision.APPROVE and principal.token_id is not None:
        own_fact = fact.created_by_user_id == principal.user_id and (
            fact.created_by_token_id is not None
            or fact.source_type in (MCP_SOURCE_TYPE, ASSISTANT_SOURCE_TYPE)
        )
        own_edit = any(
            "token_id" in author and author["user_id"] == str(principal.user_id)
            for author in fact.fact_text_authors.values()
        )
        replaces_text = any(getattr(fact, field) != value for field, value in edits.items())
        if fact.created_by_token_id == principal.token_id or own_fact or own_edit or replaces_text:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "fact.self_review",
                "You cannot approve this fact with your token.",
            )
        if await _needs_person(session, fact):
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "fact.person_review_required",
                "A person must approve this fact: an agent changed its evidence, a redo "
                "was asked of it, its evidence changed since it was written or it was read "
                "from a scan.",
            )
    if decision is ReviewDecision.APPROVE:
        # The inbox binds an approval to the version it listed instead.
        if review_revision is None and expected_updated_at is None:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "fact.revision_required",
                "A review revision is required to approve a fact.",
            )
        if review_revision is not None and review_revision != fact.review_revision:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "fact.revision_conflict",
                "The fact changed. Read it again before approving.",
            )
    if safe_only:
        await _require_safe_approval(session, principal, fact)
    changed = _apply_edit(fact, edits, principal)
    await _rebase_rewritten_fact(session, fact, changed)
    previous = fact.review_status
    fact.review_status = (
        ReviewStatus.APPROVED if decision is ReviewDecision.APPROVE else ReviewStatus.REJECTED
    )
    if changed or fact.review_status is not previous:
        _record_changer(fact, Provenance.of(principal, client_name), agent=agent)
        await session.flush()
        await _emit(session, decision.value, fact, previous=previous, edited=changed)
    return fact


async def _needs_person(session: AsyncSession, fact: MemoryItem) -> bool:
    """Whether only a person may approve the fact: a token changed its evidence (whoever's),
    someone asked for a redo of it, or it is possibly stale (its evidence changed since it
    was written), or it comes from a scan. An agent never approves what an agent reworked, nor
    what may no longer hold or be misread."""
    if fact.evidence_changed or fact.evidence_needs_confirmation:
        return True
    if await _taken_from_scan(session, fact.id):
        return True
    if any(
        writer.startswith("evidence:") and "token_id" in author
        for writer, author in (fact.fact_text_authors or {}).items()
    ):
        return True
    found = (await derivations.signals(session, [fact.id])).get(fact.id)
    return found is not None and found.flagged


async def _require_safe_approval(
    session: AsyncSession, principal: Principal, fact: MemoryItem
) -> None:
    if (
        fact.review_status is ReviewStatus.PENDING
        and not fact.evidence_changed
        and not fact.evidence_needs_confirmation
        and not fact.evidence_lost
    ):
        evidence = (await evidence_of(session, principal, [fact.id]))[fact.id]
        if evidence and all(
            link.reference.state is ReferenceState.AVAILABLE and not link.changed
            for link in evidence
        ):
            report = await session.scalar(
                select(MemoryReport.id)
                .where(MemoryReport.item_id == fact.id, MemoryReport.status == ReportStatus.OPEN)
                .limit(1)
            )
            if report is None and not await _has_stale_mirror_evidence(session, principal, fact):
                return
    raise ApiError(
        status.HTTP_409_CONFLICT,
        "fact.safe_approval_ineligible",
        "This fact is no longer eligible for safe approval.",
    )


async def _has_stale_mirror_evidence(
    session: AsyncSession, principal: Principal, fact: MemoryItem
) -> bool:
    scope = permissions.access_scope_cte(principal, project_id=fact.project_id)
    pending_page = select(Page.id).where(
        MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
        Page.id.cast(String) == MemoryItem.external_id,
        Page.project_id == MemoryItem.project_id,
        Page.memory_sync_requested_at.is_not(None),
    )
    pending_board = select(Whiteboard.id).where(
        MemoryItem.source_type == WHITEBOARD_SOURCE_TYPE,
        Whiteboard.id.cast(String) == MemoryItem.external_id,
        Whiteboard.project_id == MemoryItem.project_id,
        Whiteboard.mirror_state == MirrorState.PENDING,
    )
    # A refresh can clear the pending marker after evidence_of read the old hash.
    # Check the marker and the current hash in the same database snapshot.
    stale = (
        select(MemoryItem.id)
        .join(scope, reachable(principal, scope))
        .join(FactEvidence, FactEvidence.source_id == MemoryItem.id)
        .where(
            FactEvidence.fact_id == fact.id,
            MemoryItem.kind == MemoryKind.PAGE,
            or_(
                MemoryItem.content_hash != FactEvidence.content_hash,
                pending_page.exists(),
                pending_board.exists(),
            ),
        )
    )
    return bool(await session.scalar(select(stale.exists())))


async def set_verified(
    session: AsyncSession,
    principal: Principal,
    fact_id: uuid.UUID,
    verified: bool,
    *,
    summary_revision: str | None = None,
) -> MemoryItem:
    """Mark an approved fact as confirmed by a human, or take the mark back (editor role).

    With ``summary_revision``, the fact as a summary the person was shown, verifying confirms
    it against its evidence as it is now (:func:`derivations.confirm`): ``evidence_changed``
    and a redo asked of it are cleared, unless something changed since they were shown.
    Without it, the fact is verified and every flag stays: a person confirms only what
    they saw.
    """
    fact, _ = await get_manageable(session, principal, fact_id)
    _ensure_fact(fact)
    permissions.ensure_browser_session(principal)
    if verified and fact.review_status is not ReviewStatus.APPROVED:
        raise RuleViolation("Approve the fact before verifying it")
    if verified or fact.verified:
        _record_changer(fact, Provenance.of(principal))
    if verified:
        if summary_revision is not None:
            await derivations.confirm(session, fact, principal=principal, revision=summary_revision)
        fact.verified = True
        fact.verified_by_id = principal.user_id
        fact.verified_at = datetime.now(UTC)
    else:
        _unverify(fact)
    await session.flush()
    await _emit(session, "verify" if verified else "unverify", fact)
    return fact


# --- Levels -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LevelChange:
    item: MemoryItem
    audience: AudienceChange


async def _audience_change(
    session: AsyncSession, item: MemoryItem, level_rank: int
) -> AudienceChange:
    return AudienceChange(
        from_level_rank=item.level_rank,
        to_level_rank=level_rank,
        before=await audience_size(
            session, item.workspace_id, item.project_id, item.level_rank, item.audience_id
        ),
        after=await audience_size(
            session, item.workspace_id, item.project_id, level_rank, item.audience_id
        ),
    )


async def _evidence_floor(session: AsyncSession, fact: MemoryItem) -> int | None:
    """The highest level among the evidence of a fact, trashed evidence included."""
    source = aliased(MemoryItem)
    levels = await session.scalars(
        select(source.level_rank)
        .join(FactEvidence, FactEvidence.source_id == source.id)
        .where(FactEvidence.fact_id == fact.id)
        .with_for_update(read=True, of=source)
    )
    return max(levels, default=None)


async def _load_for_level_change(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, level_rank: int
) -> tuple[MemoryItem, ProjectAccess]:
    item, access = await get_manageable(session, principal, item_id)
    _ensure_not_mirror(item)
    await ensure_level_exists(session, item.workspace_id, level_rank)
    return item, access


async def preview_level_change(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, level_rank: int
) -> AudienceChange:
    """The audience an item would have at another level, without changing it (editor role)."""
    item, _ = await _load_for_level_change(session, principal, item_id, level_rank)
    return await _audience_change(session, item, level_rank)


async def raise_level(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, level_rank: int
) -> LevelChange:
    """Raise the level of an item (editor role, up to their clearance).

    The facts derived from the item are raised with it when they would end
    below: a fact is never below its evidence.
    """
    item, access = await _load_for_level_change(session, principal, item_id, level_rank)
    if level_rank == item.level_rank:
        raise RuleViolation("The item already has this level")
    if level_rank < item.level_rank:
        raise RuleViolation(
            "This would lower the level: lowering widens the audience and must be asked explicitly"
        )
    permissions.ensure_can_assign_level(access, level_rank)
    audience = await _audience_change(session, item, level_rank)
    item.level_rank = level_rank
    writer = Provenance.of(principal)
    _record_changer(item, writer)
    await session.flush()
    await _emit(
        session,
        "raise_level",
        item,
        **{"from": audience.from_level_rank, "to": level_rank},
        audience_before=audience.before,
        audience_after=audience.after,
    )
    await _raise_derived_facts(session, item, writer)
    return LevelChange(item, audience)


async def _raise_derived_facts(
    session: AsyncSession, evidence: MemoryItem, writer: Provenance
) -> None:
    for fact in await _derived_facts(session, [evidence.id]):
        if fact.level_rank < evidence.level_rank:
            _record_changer(fact, writer)
            previous, fact.level_rank = fact.level_rank, evidence.level_rank
            await session.flush()
            await _emit(
                session,
                "raise_level",
                fact,
                **{"from": previous, "to": fact.level_rank},
                cause="evidence_raised",
            )


async def lower_level(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, level_rank: int
) -> LevelChange:
    """Lower the level of an item: the explicit, audited widening of its audience.

    Requires the editor role. A fact cannot go below the highest level of its
    evidence. Facts derived from the item keep their level. The returned
    audience says how many more people can read the item; the same numbers are
    in the audit event ``memory_item.lower_level``.
    """
    item, _ = await _load_for_level_change(session, principal, item_id, level_rank)
    if level_rank >= item.level_rank:
        raise RuleViolation("This is not a lower level than the one the item has")
    from syna.pages.dependencies import check_place

    await check_place(session, principal, item.id, item.workspace_id, item.project_id, level_rank)
    permissions.ensure_browser_session(principal)
    if item.kind is MemoryKind.FACT:
        floor = await _evidence_floor(session, item)
        if floor is not None and level_rank < floor:
            raise RuleViolation("A fact cannot have a level below its evidence")
    audience = await _audience_change(session, item, level_rank)
    item.level_rank = level_rank
    _record_changer(item, Provenance.of(principal))
    await session.flush()
    await _emit(
        session,
        "lower_level",
        item,
        **{"from": audience.from_level_rank, "to": level_rank},
        audience_before=audience.before,
        audience_after=audience.after,
        gained=audience.gained,
    )
    return LevelChange(item, audience)


# --- Audiences --------------------------------------------------------------


async def set_audience(
    session: AsyncSession,
    item_ids: Collection[uuid.UUID],
    audience_id: uuid.UUID | None,
    *,
    retire_conflicts: bool = False,
    writer: Provenance = UNKNOWN_WRITER,
) -> int:
    """Restrict source or page items to an audience, or clear it with ``None``.

    For the domain that owns the content, when a conversation becomes private
    or stops being so; no endpoint reaches it. Clearing or replacing an
    audience widens who can read: every change emits
    ``memory_item.change_audience``. The facts derived from the items follow
    their evidence; the change is refused when it would leave a fact with
    evidence of two audiences. Returns the number of items changed, facts
    included.
    """
    items = list(
        await session.scalars(
            select(MemoryItem)
            .where(MemoryItem.id.in_(item_ids))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if any(item.kind is MemoryKind.FACT for item in items):
        raise RuleViolation("A fact takes the audience of its evidence")
    changes = [(item, item.audience_id) for item in items if item.audience_id != audience_id]
    record_writer = await has_change_writers(session)
    for item, _ in changes:
        if record_writer:
            _record_changer(item, writer)
        item.audience_id = audience_id
    await session.flush()
    changes += await _facts_follow(
        session, [item.id for item, _ in changes], retire_conflicts=retire_conflicts, writer=writer
    )
    for item, previous in changes:
        await _emit(session, "change_audience", item, **{"from": previous, "to": item.audience_id})
    return len(changes)


async def set_audience_at_once(
    session: AsyncSession, chosen: ColumnElement[bool], audience_id: uuid.UUID | None
) -> None:
    """Give all the ``chosen`` items an audience, however many: for the mirrors of pages whose
    audience changes together, which their ``page.change_privacy`` announces. The facts derived
    from them follow, each with an event of its own, as in :func:`set_audience`."""
    values: dict[str, Any] = {"audience_id": audience_id}
    if await has_change_writers(session):
        values |= {
            "updated_by_user_id": None,
            "updated_by_is_agent": False,
            "updated_by_client": None,
        }
    changed = await session.scalars(
        update(MemoryItem)
        .where(
            chosen,
            MemoryItem.kind != MemoryKind.FACT,
            MemoryItem.audience_id.is_distinct_from(audience_id),
        )
        .values(values)
        .returning(MemoryItem.id)
        .execution_options(synchronize_session="fetch")
    )
    facts = await _facts_follow(session, list(changed), retire_conflicts=True)
    for fact, previous in facts:
        await _emit(session, "change_audience", fact, **{"from": previous, "to": fact.audience_id})


async def _facts_follow(
    session: AsyncSession,
    item_ids: list[uuid.UUID],
    *,
    retire_conflicts: bool,
    writer: Provenance = UNKNOWN_WRITER,
) -> list[tuple[MemoryItem, uuid.UUID | None]]:
    """Give the facts derived from these items the audience of their evidence; returns those
    that changed, each with the audience it had."""
    changes: list[tuple[MemoryItem, uuid.UUID | None]] = []
    facts = await _derived_facts(session, item_ids) if item_ids else []
    if not facts:
        return changes
    record_writer = await has_change_writers(session)
    source = aliased(MemoryItem)
    held = set(
        await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.id.in_([fact.id for fact in facts]), MemoryItem.audience_held
            )
        )
    )
    for fact in facts:
        audiences = set(
            await session.scalars(
                select(source.audience_id)
                .join(FactEvidence, FactEvidence.source_id == source.id)
                .where(FactEvidence.fact_id == fact.id)
            )
        ) - {None}
        if fact.evidence_lost and fact.audience_id is not None:
            # Older purges may already have removed the private source.
            await _delete(session, [fact.id], "evidence_purged")
            continue
        if fact.audience_id is not None and fact.id in held:
            # Its audience came also from evidence it no longer names: the text still holds
            # what only that audience read, as if that evidence were still there.
            audiences.add(fact.audience_id)
        if len(audiences) > 1:
            if not retire_conflicts:
                raise RuleViolation("A fact would be left with evidence of different audiences")
            await _delete(session, [fact.id], "incompatible_evidence_audiences")
            continue
        inherited = audiences.pop() if audiences else None
        if fact.audience_id != inherited:
            changes.append((fact, fact.audience_id))
            if record_writer:
                _record_changer(fact, writer)
            fact.audience_id = inherited
    await session.flush()
    return changes


# --- Page mirrors -----------------------------------------------------------


async def move_project_items(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    workspace_id: uuid.UUID | None = None,
    level_ranks: dict[int, int] | None = None,
    item_levels: Mapping[uuid.UUID, int] | None = None,
) -> list[uuid.UUID]:
    """Move a project or a closed set of items and their evidence in one statement."""
    evidence = update(FactEvidence).where(FactEvidence.project_id == source_id)
    items = update(MemoryItem).where(MemoryItem.project_id == source_id)
    values = {"project_id": target_id, "updated_at": MemoryItem.updated_at}
    if workspace_id is not None:
        # Only whole projects change workspace.
        assert level_ranks is not None
        assert item_levels is None
        values["workspace_id"] = workspace_id
    if item_levels is not None:
        if not item_levels:
            return []
        evidence = evidence.where(matches_ids(FactEvidence.fact_id, item_levels))
        items = items.where(matches_ids(MemoryItem.id, item_levels))
        by_level = defaultdict(list)
        for item_id, rank in item_levels.items():
            by_level[rank].append(item_id)
        values["level_rank"] = case(
            *((matches_ids(MemoryItem.id, ids), rank) for rank, ids in by_level.items()),
            else_=MemoryItem.level_rank,
        )
    elif level_ranks is not None:
        values["level_rank"] = case(
            level_ranks, value=MemoryItem.level_rank, else_=MemoryItem.level_rank
        )
    return list(
        await session.scalars(
            items.values(**values)
            .add_cte(evidence.values(project_id=target_id).cte("moved_evidence"))
            .returning(MemoryItem.id)
            .execution_options(synchronize_session=False)
        )
    )


async def publish_project_move(
    session: AsyncSession, item_ids: list[uuid.UUID], source_id: uuid.UUID
) -> None:
    for batch in batched(item_ids, 1000):
        for item in await session.scalars(
            select(MemoryItem)
            .where(MemoryItem.id.in_(batch))
            .execution_options(populate_existing=True)
        ):
            await _emit(session, "move", item, audit=False, from_project_id=source_id)


def tied_to_project() -> ColumnElement[bool]:
    """Items that cannot leave their project on their own: kept in sync by a connection,
    read by an audience, or part of a tree of items."""
    child = aliased(MemoryItem)
    return or_(
        MemoryItem.connection_id.is_not(None),
        MemoryItem.audience_id.is_not(None),
        MemoryItem.parent_id.is_not(None),
        select(child.id).where(child.parent_id == MemoryItem.id).exists(),
    )


@dataclass
class SourcesMove:
    """What goes with files to another project: the items that move, at their level there,
    and the sources that stay because something that stays needs them. ``split`` are the
    facts that stay although they rest on a page that goes: moving it loses their evidence.
    ``widening`` are the sources among ``staying`` held back only because moving them would
    show them to more people."""

    levels: dict[uuid.UUID, int]
    staying: set[uuid.UUID]
    split: set[uuid.UUID]
    widening: set[uuid.UUID]


async def editors_gain(
    session: AsyncSession, workspace_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID
) -> set[tuple[int, int]]:
    """The clearances, in the source and in the target project, of the editors of the target
    who are not editors at that clearance in the source: content only editors see gains
    readers by moving when its level is above the first and up to the second."""
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    rows = (
        await session.execute(
            select(overview.c.user_id, overview.c.project_id, overview.c.clearance_rank).where(
                overview.c.project_id.in_((source_id, target_id)),
                overview.c.role.in_(EDITOR_ROLES),
            )
        )
    ).all()
    before = {row.user_id: row.clearance_rank for row in rows if row.project_id == source_id}
    return {
        (before.get(row.user_id, -1), row.clearance_rank)
        for row in rows
        if row.project_id == target_id and before.get(row.user_id, -1) < row.clearance_rank
    }


async def plan_sources_move(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    sources: Mapping[uuid.UUID, int],
    mirrors: Mapping[uuid.UUID, int],
    *,
    allowed: Collection[uuid.UUID] | None = None,
    kept: Collection[uuid.UUID] = (),
) -> SourcesMove:
    """Which sources of a project move to another one with the facts derived from them.

    For the files that follow the pages showing them: ``sources`` are their items, with
    the level of the pages, and ``mirrors`` the mirrors of the pages and whiteboards that
    move, at their level. ``kept`` are sources among them that stay whatever the facts
    need (something else in the project uses their file). A fact moves when all its
    evidence moves; a fact that cannot (it rests on evidence that stays, is tied to its
    project (:func:`tied_to_project`), or only editors read it and more of them would)
    keeps its sources in place, and so on until nothing changes: no evidence is lost. ``allowed``
    limits what may move (an undo moves back only what went). A source ends at least at the
    level given for it and a fact at least at the level of its evidence: no level goes
    down. A fact that stays while it rests on both a mirror that goes and a source held
    back is ``split``: the move must not happen. Nothing is changed.
    """
    if not sources and not mirrors:
        return SourcesMove({}, set(), set(), set())
    rows = list(
        await session.scalars(
            select(MemoryItem)
            .where(matches_ids(MemoryItem.id, sources), MemoryItem.project_id == source_id)
            .order_by(MemoryItem.id)
            .with_for_update()
        )
    )
    levels = {item.id: max(item.level_rank, sources[item.id]) for item in rows}
    # The facts of the mirrors too: one whose evidence is all on pages that move goes with them.
    facts = [
        fact
        for fact in await _derived_facts(session, [*levels, *mirrors])
        if fact.id not in levels and fact.id not in mirrors
    ]
    evidence: dict[uuid.UUID, set[uuid.UUID]] = {}
    for fact_id, evidence_id in await session.execute(
        select(FactEvidence.fact_id, FactEvidence.source_id).where(
            matches_ids(FactEvidence.fact_id, [fact.id for fact in facts])
        )
    ):
        evidence.setdefault(fact_id, set()).add(evidence_id)
    tied = set(
        await session.scalars(
            select(MemoryItem.id).where(
                matches_ids(MemoryItem.id, [fact.id for fact in facts]), tied_to_project()
            )
        )
    )
    gains = await editors_gain(session, workspace_id, source_id, target_id)

    def widens(item: MemoryItem, level: int) -> bool:
        editors_only = item.trashed_at is not None or (
            item.kind is MemoryKind.FACT and item.review_status is not ReviewStatus.APPROVED
        )
        return editors_only and any(low < level <= high for low, high in gains)

    staying = {
        item.id
        for item in rows
        if item.id in kept
        or widens(item, levels[item.id])
        or (allowed is not None and item.id not in allowed)
    }
    candidates = levels.keys() | mirrors.keys()
    moving: dict[uuid.UUID, int] = {}
    while True:
        present = {**{i: r for i, r in levels.items() if i not in staying}, **mirrors}
        moving = {}
        # Held for a fact that must stay, apart from those held only so that no more people
        # see a fact (to say why a source stays).
        held: set[uuid.UUID] = set()
        held_widening: set[uuid.UUID] = set()
        for fact in facts:
            level = max(fact.level_rank, *(present.get(i, 0) for i in evidence[fact.id]))
            if (
                fact.id in tied
                or not evidence[fact.id] <= candidates
                or (allowed is not None and fact.id not in allowed)
            ):
                # Something outside the move needs it: it stays whoever reads the target.
                held |= evidence[fact.id] & levels.keys()
            elif widens(fact, level):
                held_widening |= evidence[fact.id] & levels.keys()
            elif not evidence[fact.id] <= present.keys():
                held |= evidence[fact.id] & levels.keys()
            else:
                moving[fact.id] = level
        if held | held_widening <= staying:
            break
        staying |= held | held_widening
    widening = {
        item.id
        for item in rows
        if item.id in staying
        and item.id not in kept
        and (allowed is None or item.id in allowed)
        and (widens(item, levels[item.id]) or (item.id in held_widening and item.id not in held))
    }
    needed = {i for fact_id in moving for i in evidence[fact_id] if i in mirrors}
    # The mirror follows its page whatever the facts need: holding the other sources back
    # would not keep such a fact whole.
    split = {
        fact.id
        for fact in facts
        if fact.id not in moving
        and evidence[fact.id] & mirrors.keys()
        and evidence[fact.id] & staying
    }
    return SourcesMove(
        {
            **{i: rank for i, rank in levels.items() if i not in staying},
            **{i: mirrors[i] for i in needed},
            **moving,
        },
        staying,
        split,
        widening,
    )


async def move_planned(
    session: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    levels: Mapping[uuid.UUID, int],
    *,
    writer: Provenance = UNKNOWN_WRITER,
) -> list[uuid.UUID]:
    """Move the items of a :func:`plan_sources_move` to their project and level, with their
    evidence. A page mirror among them leaves the facts that stay as moving its page would
    (they are detached); the rest of its facts go with it. Items and evidence move in one
    statement, so the composite foreign keys hold. Returns the ids of the items moved."""
    if not levels:
        return []
    mirrors = list(
        await session.scalars(
            select(MemoryItem.id).where(
                MemoryItem.id.in_(list(levels)), MemoryItem.kind == MemoryKind.PAGE
            )
        )
    )
    await _detach_derived_facts(session, mirrors, "evidence_moved", keep=set(levels), writer=writer)
    moved = await move_project_items(session, source_id, target_id, item_levels=levels)
    await publish_project_move(session, moved, source_id)
    return moved


async def _find_page_mirror(session: AsyncSession, page_id: uuid.UUID) -> MemoryItem | None:
    return await session.scalar(
        select(MemoryItem)
        .where(MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(page_id))
        .with_for_update()
    )


def _written(body: str, title: str | None, title_line: Callable[[str | None], str] | None) -> str:
    """The text of a mirror as it was written: without the title the body may start with."""
    if title_line is None:
        return body
    head = title_line(title)
    return "" if body == head else body.removeprefix(f"{head}\n")


async def mirror_page(
    session: AsyncSession,
    *,
    page_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    title: str | None,
    body: str,
    url: str | None = None,
    author_user_id: uuid.UUID | None = None,
    updated_at: datetime | None = None,
    written_at: datetime | None = None,
    source_type: str = PAGE_SOURCE_TYPE,
    item_type: str = "page",
    writer: Provenance = UNKNOWN_WRITER,
    audience_id: uuid.UUID | None = None,
    title_line: Callable[[str | None], str] | None = None,
    mark: datetime | None = None,
) -> MemoryItem:
    """Create or refresh the memory item that mirrors a page (kind ``page``).

    Other content objects with their own id (a whiteboard) are mirrored the same
    way, with their own ``source_type`` and ``item_type``, which apply on creation.
    ``written_at`` is when the text was written (``updated_at`` when not given): a redo
    asked after it is not done by it. With ``title_line``, the body starts with the title as
    it renders it (a database row): a new title alone is not a new text. ``mark`` is the
    mark of the stored change of the page this takes in (``synced_mark_at``).

    The page decides everything: the mirror takes its project, level and plain
    text as given, and the pages domain is the one that audits a level or
    project change of the page. What follows here is the derived-content rule:
    raising the level raises the facts derived from the mirror, and moving it
    to another project detaches them as a purge would. A mirror removed without
    purge comes back with the next call.
    """
    project = await _project(session, project_id)
    mirror = await _find_page_mirror(session, page_id)
    if mirror is None:
        mirror = MemoryItem(
            kind=MemoryKind.PAGE,
            audience_id=audience_id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            level_rank=level_rank,
            source_type=source_type,
            external_id=str(page_id),
            item_type=item_type,
            title=title,
            body=body,
            body_format="text",
            url=url,
            labels=[],
            meta={},
            author_name=await _user_name(session, author_user_id),
            author_user_id=author_user_id,
            created_by_user_id=author_user_id,
            source_updated_at=updated_at,
            written_at=written_at or updated_at or func.now(),
        )
        mirror.content_hash = _item_hash(mirror)
        mirror.content_changed_at = mirror.written_at
        mirror.synced_mark_at = mark
        session.add(mirror)
        await session.flush()
        await _emit(session, "create", mirror, item_type=mirror.item_type)
        return mirror

    # Not an update of the item: it keeps its time.
    await session.execute(
        update(MemoryItem)
        .where(MemoryItem.id == mirror.id, MemoryItem.synced_mark_at.is_distinct_from(mark))
        .values(synced_mark_at=mark, updated_at=MemoryItem.updated_at)
        .execution_options(synchronize_session=False)
    )
    if mirror.audience_id != audience_id:
        await set_audience(session, [mirror.id], audience_id, writer=writer)
    if mirror.workspace_id != project.workspace_id:
        raise RuleViolation("Content cannot be moved across workspaces")
    changed = []
    if mirror.project_id != project.id:
        await _detach_derived_facts(session, [mirror.id], "evidence_moved", writer=writer)
        mirror.project_id = project.id
        changed.append("project")
    raised = level_rank > mirror.level_rank
    if mirror.level_rank != level_rank:
        mirror.level_rank = level_rank
        changed.append("level")
    rewritten = _written(mirror.body, mirror.title, title_line) != _written(body, title, title_line)
    renamed = (mirror.title, mirror.url) != (title, url)
    if (mirror.title, mirror.body, mirror.url) != (title, body, url):
        mirror.title, mirror.body, mirror.url = title, body, url
        mirror.content_hash = _item_hash(mirror)
        changed.append("content")
    if updated_at is not None:
        mirror.source_updated_at = updated_at
    await session.flush()
    if mirror.trashed_at is not None:
        await _restore(session, mirror, writer)
    if raised:
        await _raise_derived_facts(session, mirror, writer)
    if rewritten:
        mirror.written_at = written_at or updated_at or func.now()
        if not renamed:
            # The text changed when it was written, not when its mirror caught up. A rename
            # taken in with it is later: the content then changed now (the hash, above).
            mirror.content_changed_at = mirror.written_at
        await derivations.rewritten(session, mirror, written_at or updated_at)
    if changed:
        await _refresh_evidence_changed(session, [mirror.id], writer)
        await _emit(session, "update", mirror, changed=changed)
    return mirror


async def remove_page_mirror(
    session: AsyncSession,
    page_id: uuid.UUID,
    *,
    purge: bool = False,
    reason: str = "page_removed",
    writer: Provenance = UNKNOWN_WRITER,
) -> bool:
    """Take the mirror of a page out of the memory. False when the page has none.

    Call it without ``purge`` when the page goes to the trash (the mirror is
    hidden and :func:`mirror_page` brings it back) and with ``purge=True`` when
    the page is purged.
    """
    mirror = await _find_page_mirror(session, page_id)
    if mirror is None:
        return False
    if await derivations.keep_unmirrored(session, mirror.id):
        await _refresh_evidence_changed(session, [mirror.id], writer)
    if purge:
        await _purge(session, [mirror.id], reason, writer)
    else:
        await _trash(session, [mirror.id], TrashReason.SOURCE)
    return True


# --- Reports ----------------------------------------------------------------


async def report_item(
    session: AsyncSession,
    principal: Principal,
    item_id: uuid.UUID,
    *,
    reason: ReportReason,
    note: str | None = None,
) -> MemoryReport:
    """Say that an item or a fact is wrong or outdated. Anyone who can read it may report it."""
    item = await get_readable(session, principal, item_id)
    report = MemoryReport(item_id=item.id, reporter_id=principal.user_id, reason=reason, note=note)
    session.add(report)
    await session.flush()
    await events.emit(
        session,
        "memory_report.create",
        workspace_id=item.workspace_id,
        target_type="memory_report",
        target_id=report.id,
        metadata={"item_id": item.id, "project_id": item.project_id, "reason": reason},
    )
    return report


async def resolve_report(
    session: AsyncSession,
    principal: Principal,
    report_id: uuid.UUID,
    resolution: ReportStatus,
) -> MemoryReport:
    """Close a report as resolved or dismissed (editor role on the reported item)."""
    if resolution is ReportStatus.OPEN:
        raise ValueError("A report is closed as resolved or dismissed")
    report = await session.get(MemoryReport, report_id, with_for_update=True)
    if report is None:
        raise ItemNotFound("Report not found")
    try:
        item, _ = await get_manageable(session, principal, report.item_id)
    except ItemNotFound:
        raise ItemNotFound("Report not found") from None
    if report.status is not ReportStatus.OPEN:
        raise Conflict("This report is already closed")
    report.status = resolution
    report.resolved_by_id = principal.user_id
    report.resolved_at = datetime.now(UTC)
    await session.flush()
    await events.emit(
        session,
        "memory_report.resolve",
        workspace_id=item.workspace_id,
        target_type="memory_report",
        target_id=report.id,
        metadata={"item_id": item.id, "project_id": item.project_id, "resolution": resolution},
    )
    return report
