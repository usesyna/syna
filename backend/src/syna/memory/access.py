"""Reading the memory through the access scope of ``syna.permissions``.

Everything that returns memory to a caller builds on :func:`readable`: the
project, level and audience check of ``content_visible``, minus what is in the
trash and minus the facts that are not approved.
"""

import enum
import itertools
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import CTE, ColumnElement, Select, and_, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import set_committed_value

from syna import derived, permissions
from syna.audiences.models import AudienceMember
from syna.memory.errors import Conflict, ItemNotFound, RuleViolation
from syna.memory.models import (
    WHITEBOARD_SOURCE_TYPE,
    FactEvidence,
    MemoryItem,
    MemoryKind,
    ReviewStatus,
)
from syna.permissions import Principal, ProjectAccess, Role

EDITOR_ROLES = tuple(role for role in Role if role.at_least(Role.EDITOR))
# Items resolved at once by id.
_BATCH = 10_000

# Source items that mirror a conversation (``syna.messaging.mirror``).
CONVERSATION_SOURCE_TYPE = "messaging"
# What a person asked Syna to remember about themselves (``syna.memory.personal``): changed
# and deleted there only, with their browser session.
PERSONAL_SOURCE_TYPE = "personal"


def within_conversations_option(
    principal: Principal, item: type[MemoryItem] = MemoryItem
) -> ColumnElement[bool]:
    """Nothing a conversation contributes to the memory, for a credential that receives
    no conversation text (``permissions.reaches_conversations``).

    That is what mirrors a conversation, whoever can read the channel, and a
    fact whose evidence is only that.
    """
    if permissions.reaches_conversations(principal):
        return true()
    return without_conversations(item)


def without_conversations(item: type[MemoryItem] = MemoryItem) -> ColumnElement[bool]:
    """Whether an item can be read without access to conversations."""
    evidence = aliased(MemoryItem)
    only_conversations = (
        select(
            func.coalesce(func.bool_and(evidence.source_type == CONVERSATION_SOURCE_TYPE), False)
        )
        .join(FactEvidence, FactEvidence.source_id == evidence.id)
        .where(FactEvidence.fact_id == item.id)
        .correlate(item)
        .scalar_subquery()
    )
    return and_(item.source_type != CONVERSATION_SOURCE_TYPE, ~only_conversations)


def reachable(
    principal: Principal,
    scope: CTE,
    item: type[MemoryItem] = MemoryItem,
    *,
    correlate_inputs: bool = True,
    in_own_project: bool = False,
) -> ColumnElement[bool]:
    """The access check of an item: its project, its level, its audience when it has one
    and, for a token, the conversations option.

    With ``in_own_project``, what the item is derived from in its own project is judged as
    if that project were active: for an item in a trashed project."""
    return and_(
        permissions.content_visible(
            principal, scope, item.project_id, item.level_rank, audience_id=item.audience_id
        ),
        within_conversations_option(principal, item),
        derived.active_item(
            item.id,
            correlate_inputs=correlate_inputs,
            own_project=item.project_id if in_own_project else None,
        ),
    )


def shown(item: type[MemoryItem] = MemoryItem) -> ColumnElement[bool]:
    """Not in the trash and, for a fact, approved."""
    return and_(
        item.trashed_at.is_(None),
        or_(item.kind != MemoryKind.FACT, item.review_status == ReviewStatus.APPROVED),
    )


def emptied(item: type[MemoryItem] = MemoryItem) -> ColumnElement[bool]:
    """Whether an item is the day of a conversation whose messages all moved to their threads
    (``syna.messaging.mirror``). It is there for what was written from it: nothing lists it."""
    return and_(item.source_type == CONVERSATION_SOURCE_TYPE, item.body == "")


def readable(
    principal: Principal, scope: CTE, item: type[MemoryItem] = MemoryItem
) -> ColumnElement[bool]:
    """Join condition between ``memory_items`` and the access scope for anything that reads."""
    return and_(reachable(principal, scope, item), shown(item))


def evidence_readable(principal: Principal, scope: CTE) -> ColumnElement[bool]:
    """Every evidence item behind the projected fact is currently readable."""
    source = aliased(MemoryItem)
    readable_source = (
        select(source.id)
        .join_from(source, scope, readable(principal, scope, source))
        .where(source.id == FactEvidence.source_id)
        .correlate(FactEvidence)
        .exists()
    )
    return ~(
        select(1)
        .where(FactEvidence.fact_id == MemoryItem.id, ~readable_source)
        .correlate(MemoryItem)
        .exists()
    )


def manageable(
    principal: Principal,
    scope: CTE,
    item: type[MemoryItem] = MemoryItem,
    *,
    correlate_inputs: bool = True,
) -> ColumnElement[bool]:
    """Join condition for editors' views (review inbox, trash): any status, editor role."""
    return and_(
        reachable(principal, scope, item, correlate_inputs=correlate_inputs),
        scope.c.role.in_(EDITOR_ROLES),
    )


def readable_items(
    principal: Principal,
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> Select[tuple[MemoryItem]]:
    """``SELECT memory_items`` the principal can read; add filters and ordering to it."""
    scope = permissions.access_scope_cte(
        principal, workspace_id=workspace_id, project_id=project_id
    )
    return select(MemoryItem).join(scope, readable(principal, scope))


async def get_readable(
    session: AsyncSession, principal: Principal, item_id: uuid.UUID, *, review: bool = False
) -> MemoryItem:
    """Load an item the caller can read, or raise ``ItemNotFound``.

    With ``review``, editors of the project also get its facts that are pending
    or rejected.
    """
    scope = permissions.access_scope_cte(principal)
    visible = readable(principal, scope)
    if review:
        visible = or_(visible, and_(manageable(principal, scope), MemoryItem.trashed_at.is_(None)))
    item = await session.scalar(
        select(MemoryItem).join(scope, visible).where(MemoryItem.id == item_id)
    )
    if item is None:
        raise ItemNotFound()
    return (await as_read(session, principal, [item]))[0]


# --- As its reader sees it --------------------------------------------------

# The text of the rows of databases as these people read it, by the id of the page, where it
# is not the one stored; None where it is, and only its summary is not theirs. Set by
# ``syna.databases.mirror``.
row_texts: (
    Callable[
        [AsyncSession, Sequence[Principal], Collection[uuid.UUID]],
        Awaitable[dict[uuid.UUID, str | None]],
    ]
    | None
) = None


async def texts_for(
    session: AsyncSession, principals: Sequence[Principal], items: Iterable
) -> dict[uuid.UUID, str | None]:
    """By item id, the text these people read together of what mirrors a row, when one of them
    is external: None where it is the one stored. ``items`` have an id, a kind, a source type
    and an external id."""
    mirrors = {
        uuid.UUID(item.external_id): item.id
        for item in items
        if item.kind is MemoryKind.PAGE and item.source_type != WHITEBOARD_SOURCE_TYPE
    }
    if not mirrors or row_texts is None:
        return {}
    found = await row_texts(session, principals, mirrors.keys())
    return {mirrors[page_id]: text for page_id, text in found.items()}


async def as_read(
    session: AsyncSession,
    principal: Principal | Sequence[Principal],
    items: Sequence[MemoryItem],
) -> Sequence[MemoryItem]:
    """The items with the text the caller reads, or that several people read together.
    Whatever gives, matches or hands to a model the text of items loaded for a caller passes
    them here first.

    Nothing is written: the text is set as if it had been read so. The summary of a row was
    made from the whole text, maybe an earlier one: an external person never reads it."""
    readers = [principal] if isinstance(principal, Principal) else principal
    texts = await texts_for(session, readers, items)
    for item in items:
        if item.id in texts:
            set_committed_value(item, "summary", None)
            if (text := texts[item.id]) is not None:
                set_committed_value(item, "body", text)
    return items


def title_or_start() -> ColumnElement[str]:
    """The title of an item, or how its text starts: of a page its first line only, since
    what follows in the text of a row is not read alike by everybody (:func:`as_read`)."""
    first_line = func.split_part(MemoryItem.body, "\n", 1)
    start = case((MemoryItem.kind == MemoryKind.PAGE, first_line), else_=MemoryItem.body)
    return func.coalesce(func.nullif(MemoryItem.title, ""), func.left(start, 160))


async def get_manageable(
    session: AsyncSession,
    principal: Principal,
    item_id: uuid.UUID,
    *,
    trashed: bool = False,
) -> tuple[MemoryItem, ProjectAccess]:
    """Load an item to change it: the caller must reach it and be an editor of its project.

    The row is locked until the end of the transaction. A caller who can read
    the item but not edit it gets 403; one who cannot read it gets 404, also
    when it exists (in the trash, pending review, above their clearance).
    """
    scope = permissions.access_scope_cte(principal)
    row = (
        await session.execute(
            select(MemoryItem, scope.c.role, scope.c.clearance_rank)
            .join(scope, reachable(principal, scope))
            .where(MemoryItem.id == item_id)
            .with_for_update(of=MemoryItem)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise ItemNotFound()
    item, role, clearance_rank = row
    access = ProjectAccess(
        principal.user_id, item.workspace_id, item.project_id, role, clearance_rank
    )
    if not role.at_least(Role.EDITOR):
        if item.trashed_at is not None or item.review_status in (
            ReviewStatus.PENDING,
            ReviewStatus.REJECTED,
        ):
            raise ItemNotFound()
        permissions.ensure_role(access, Role.EDITOR)
    if item.source_type == PERSONAL_SOURCE_TYPE:
        raise RuleViolation("This is something Syna remembers about a person: they change it")
    if trashed and item.trashed_at is None:
        raise Conflict("The item is not in the trash")
    if not trashed and item.trashed_at is not None:
        raise ItemNotFound()
    return item, access


# --- References -------------------------------------------------------------


class ReferenceState(enum.StrEnum):
    AVAILABLE = "available"
    # The caller cannot read it, it is elsewhere, or it does not exist (any more): one
    # placeholder for all of them, so that nothing about it, existence included, is shown.
    RESTRICTED = "restricted"
    # In the trash, where the caller could read it.
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class Reference:
    """How an item referenced from elsewhere may be shown to a caller."""

    state: ReferenceState
    item: MemoryItem | None = None


RESTRICTED = Reference(ReferenceState.RESTRICTED)
REMOVED = Reference(ReferenceState.REMOVED)


async def resolve_references(
    session: AsyncSession,
    principal: Principal,
    item_ids: Iterable[uuid.UUID],
    *,
    workspace_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, Reference]:
    """Resolve item ids (citations, parents, evidence) into what the caller may see of each.

    Only ``AVAILABLE`` references carry the item. Render the others as
    placeholders, and never show how many of them there are. Nothing is looked
    up beyond the caller's scope: an id the caller cannot reach, whether it
    exists or not, is ``RESTRICTED``. With ``workspace_id`` (the workspace of the
    content holding the reference), items of other workspaces count as unreachable.
    """
    ids = set(item_ids)
    if not ids:
        return {}
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    within_reach: list[MemoryItem] = []
    # In batches: a statement takes at most 65,535 parameters.
    for batch in itertools.batched(ids, _BATCH):
        within_reach += await session.scalars(
            select(MemoryItem)
            .join(scope, reachable(principal, scope))
            .where(MemoryItem.id.in_(batch))
        )
    await as_read(session, principal, within_reach)
    references = {}
    for item in within_reach:
        if item.kind is MemoryKind.FACT and item.review_status is not ReviewStatus.APPROVED:
            references[item.id] = RESTRICTED
        elif item.trashed_at is not None:
            references[item.id] = REMOVED
        else:
            references[item.id] = Reference(ReferenceState.AVAILABLE, item)
    for item_id in ids - references.keys():
        references[item_id] = RESTRICTED
    return references


def referable(
    principal: Principal,
    scope: CTE,
    item: type[MemoryItem] = MemoryItem,
    *,
    in_own_project: bool = False,
) -> ColumnElement[bool]:
    """In SQL, whether :func:`resolve_references` shows an item as anything but ``RESTRICTED``:
    reachable, and not a fact that is pending or rejected, in the trash or not."""
    return and_(
        reachable(principal, scope, item, in_own_project=in_own_project),
        or_(item.kind != MemoryKind.FACT, item.review_status == ReviewStatus.APPROVED),
    )


async def referable_ids(
    session: AsyncSession,
    principal: Principal,
    item_ids: Iterable[uuid.UUID],
    *,
    workspace_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """The ids among ``item_ids`` that :func:`resolve_references` does not give as ``RESTRICTED``,
    without loading the items."""
    ids = set(item_ids)
    if not ids:
        return set()
    scope = permissions.access_scope_cte(principal, workspace_id=workspace_id)
    found: set[uuid.UUID] = set()
    for batch in itertools.batched(ids, _BATCH):
        found.update(
            await session.scalars(
                select(MemoryItem.id)
                .join(scope, referable(principal, scope))
                .where(MemoryItem.id.in_(batch))
            )
        )
    return found


async def read_from_scans(session: AsyncSession, item_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Which items are files whose text, or part of it, was read from a scan or a photo."""
    from syna.files.models import MemoryFile  # the files import the memory

    found: set[uuid.UUID] = set()
    for batch in itertools.batched(set(item_ids), _BATCH):
        found.update(
            await session.scalars(
                select(MemoryFile.item_id).where(
                    MemoryFile.item_id.in_(batch), MemoryFile.scanned_pages > 0
                )
            )
        )
    return found


@dataclass(frozen=True, slots=True)
class EvidenceReference:
    reference: Reference
    # The evidence no longer has the content the fact was derived from.
    changed: bool = False
    from_scan: bool = False


def _collapse(references: Iterable[Reference]) -> list[Reference]:
    """Keep the available references and at most one placeholder of each other state."""
    available = [ref for ref in references if ref.state is ReferenceState.AVAILABLE]
    states = {ref.state for ref in references}
    placeholders = [ref for ref in (RESTRICTED, REMOVED) if ref.state in states]
    return available + placeholders


async def evidence_of(
    session: AsyncSession, principal: Principal, fact_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[EvidenceReference]]:
    """The evidence of each fact as the caller may see it, without a count of what is hidden."""
    fact_ids = list(fact_ids)
    links = (
        await session.execute(
            select(FactEvidence.fact_id, FactEvidence.source_id, FactEvidence.content_hash)
            .where(FactEvidence.fact_id.in_(fact_ids))
            .order_by(FactEvidence.created_at, FactEvidence.id)
        )
    ).all()
    references = await resolve_references(session, principal, {link.source_id for link in links})
    scans = await read_from_scans(session, references)
    pinned = {(link.fact_id, link.source_id): link.content_hash for link in links}
    evidence: dict[uuid.UUID, list[EvidenceReference]] = {}
    for fact_id in fact_ids:
        collapsed = _collapse(
            [references[link.source_id] for link in links if link.fact_id == fact_id]
        )
        evidence[fact_id] = [
            EvidenceReference(
                ref,
                changed=ref.item is not None
                and pinned[fact_id, ref.item.id] != ref.item.content_hash,
                from_scan=ref.item is not None and ref.item.id in scans,
            )
            for ref in collapsed
        ]
    return evidence


async def facts_of(
    session: AsyncSession, principal: Principal, source_id: uuid.UUID
) -> list[Reference]:
    """The facts derived from an item: those the caller can read, plus one placeholder
    when approved facts exist beyond their access."""
    derived = select(FactEvidence.fact_id).where(FactEvidence.source_id == source_id)
    facts = list(
        await session.scalars(
            readable_items(principal)
            .where(MemoryItem.id.in_(derived))
            .order_by(MemoryItem.created_at, MemoryItem.id)
        )
    )
    total = await session.scalar(
        select(func.count()).select_from(MemoryItem).where(MemoryItem.id.in_(derived), shown())
    )
    references = [Reference(ReferenceState.AVAILABLE, fact) for fact in facts]
    if total > len(facts):
        references.append(RESTRICTED)
    return references


# --- Audience ---------------------------------------------------------------


async def audience_size(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    level_rank: int,
    audience_id: uuid.UUID | None = None,
) -> int:
    """How many people can read content of this level in the project.

    With ``audience_id``, only the members of that audience are counted.
    """
    overview = permissions.workspace_access_overview(workspace_id).subquery()
    stmt = select(func.count()).where(
        overview.c.project_id == project_id, overview.c.clearance_rank >= level_rank
    )
    if audience_id is not None:
        stmt = stmt.where(
            overview.c.user_id.in_(
                select(AudienceMember.user_id).where(AudienceMember.audience_id == audience_id)
            )
        )
    return await session.scalar(stmt)


async def abilities(
    session: AsyncSession, principal: Principal, item: MemoryItem
) -> dict[str, bool]:
    """What the caller may do with an item they can read, by the rules of the service.

    The role comes from the same access scope as the actions themselves. The
    item itself decides the rest: the mirror of a page is changed through its
    page, an imported item in its source, only a live fact can be verified, only an
    item in the trash can be restored. Nobody can purge by hand.
    """
    scope = permissions.access_scope_cte(principal)
    editor = (
        await session.scalar(
            select(MemoryItem.id)
            .join(scope, manageable(principal, scope))
            .where(MemoryItem.id == item.id)
        )
        is not None
    )
    live = item.trashed_at is None
    editable_kind = item.kind is not MemoryKind.PAGE
    return {
        "edit": editor and live and editable_kind and item.connection_id is None,
        "change_level": editor and live and editable_kind,
        "trash": editor and live and editable_kind,
        "restore": editor and not live and editable_kind,
        "purge": False,
        "verify": editor
        and principal.token_id is None
        and live
        and item.kind is MemoryKind.FACT
        and item.review_status is ReviewStatus.APPROVED,
    }
