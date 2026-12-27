"""The memory over REST: items, the review inbox, the trash and the ingest API.

Every query joins the access scope of the caller through ``syna.memory.access``
(``content_visible`` of ``syna.permissions`` plus the rules of the memory: the
trash is hidden and only approved facts are readable). Lists carry no totals:
a count would say how much the caller cannot see.
"""

import base64
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import ColumnElement, Select, func, select, tuple_, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from syna import limits, openapi, permissions
from syna.auth.principal import PrincipalDep, SessionPrincipalDep, still_valid
from syna.automations import service as automations
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.memory import access, derivations, listing, moves, personal, service
from syna.memory.access import ReferenceState
from syna.memory.content import SourceItem
from syna.memory.errors import RuleViolation
from syna.memory.models import MemoryItem, MemoryKind, MemoryReport, ReportStatus, ReviewStatus
from syna.memory.schemas import (
    AudienceOut,
    IngestBatch,
    IngestBatchResult,
    IngestItem,
    IngestRequest,
    IngestResult,
    ItemCan,
    ItemCreate,
    ItemFilters,
    ItemsMoved,
    ItemUpdate,
    LevelChangeOut,
    MemoryItemDetail,
    MemoryItemOut,
    MemoryLevelUpdate,
    MemoryPage,
    MoveImportedItems,
    PageFilters,
    PersonalMemoryCreate,
    PersonalMemoryOut,
    PersonalMemoryUpdate,
    RedoRequest,
    RelatedItem,
    ReportCreate,
    ReportOut,
    ReportResolve,
    ReviewBatch,
    ReviewBatchOutcome,
    ReviewBatchResult,
    ReviewCount,
    ReviewEntry,
    ReviewPage,
    ReviewRequest,
    ScopeFilters,
    SummaryConfirm,
    SummaryOut,
    SummarySourcesUpdate,
    VerifiedUpdate,
    rule_ids_of,
)
from syna.memory.service import UpsertOutcome
from syna.workspaces import people
from syna.workspaces.models import Workspace

router = APIRouter(tags=["memory"])


# --- Pagination -------------------------------------------------------------


def _encode_cursor(sort_key: datetime, item_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{sort_key.isoformat()}|{item_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        sort_key, item_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(sort_key), uuid.UUID(item_id)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid cursor") from None


async def _page(
    session: AsyncSession,
    stmt: Select[tuple[MemoryItem]],
    sort: ColumnElement[datetime],
    cursor: str | None,
    limit: int,
) -> tuple[list[MemoryItem], str | None]:
    """Newest first by ``sort``; the cursor is the position of the last item of the page."""
    stmt = stmt.add_columns(sort.label("sort_key"))
    if cursor is not None:
        stmt = stmt.where(tuple_(sort, MemoryItem.id) < tuple_(*_decode_cursor(cursor)))
    rows = (
        await session.execute(stmt.order_by(sort.desc(), MemoryItem.id.desc()).limit(limit + 1))
    ).all()
    page = rows[:limit]
    more = len(rows) > limit
    return (
        [item for item, _ in page],
        _encode_cursor(page[-1].sort_key, page[-1][0].id) if more else None,
    )


# --- Items ------------------------------------------------------------------


async def _items_out(
    session: AsyncSession, principal: permissions.Principal, items: list[MemoryItem]
) -> list[MemoryItemOut]:
    """Items as the API returns them: a parent is named only when the caller can read it."""
    await access.as_read(session, principal, items)
    parents = await access.resolve_references(
        session, principal, {item.parent_id for item in items if item.parent_id is not None}
    )
    rule_names = await _rule_names(session, principal, items)
    authors = await people.authors(session, principal, items)
    return [
        MemoryItemOut.of(
            item,
            author_name=author,
            parent_shown=item.parent_id in parents
            and parents[item.parent_id].state is ReferenceState.AVAILABLE,
            rule_names=rule_names,
        )
        for item, author in zip(items, authors, strict=True)
    ]


async def _item_out(
    session: AsyncSession, principal: permissions.Principal, item: MemoryItem
) -> MemoryItemOut:
    [author] = await people.authors(session, principal, [item])
    rule_names = await _rule_names(session, principal, [item])
    return MemoryItemOut.of(item, author_name=author, rule_names=rule_names)


async def _rule_names(
    session: AsyncSession, principal: permissions.Principal, items: list[MemoryItem]
) -> dict[uuid.UUID, str]:
    """The rules that labelled the items, by name, for those the caller can read."""
    rule_ids = {rule_id for item in items for rule_id in rule_ids_of(item)}
    return await automations.readable_rule_names(session, principal, rule_ids)


async def _search_items(
    filters: ItemFilters, principal: permissions.Principal, session: AsyncSession
) -> MemoryPage:
    """The list when ``q`` is given: what the search finds, with the filters of the list.

    The search decides what is found and in which order (best first, in pages by
    its own cursor); the items are then read again under the access rules of the list.
    """
    found = await listing.search_page(session, principal, filters)
    stmt = listing.search_items(principal, filters, [hit.item_id for hit in found.hits])
    by_id = {item.id: item for item in await session.scalars(stmt)}
    items = [by_id[hit.item_id] for hit in found.hits if hit.item_id in by_id]
    # As the search found them: a verified summary flagged since is unverified there.
    verified = {hit.item_id: hit.verified for hit in found.hits}
    return MemoryPage(
        items=[
            out.model_copy(update={"verified": out.verified and verified[out.id]})
            for out in await _items_out(session, principal, items)
        ],
        next_cursor=found.next_cursor,
    )


@router.get("/memory/items")
async def list_memory_items(
    filters: Annotated[ItemFilters, Query()], principal: PrincipalDep, session: SessionDep
) -> MemoryPage:
    """What the caller can read in the memory, most recent first.

    Without `workspace_id` or `project_id` the list spans every workspace of
    the caller. Results depend on the caller's access. With `q` the items are
    those the search finds, best match first, under the same filters.
    """
    if filters.q is not None and filters.q.strip():
        return await _search_items(filters, principal, session)
    stmt = listing.filtered_items(principal, filters)
    items, next_cursor = await _page(
        session, stmt, MemoryItem.occurred_at, filters.cursor, filters.limit
    )
    return MemoryPage(items=await _items_out(session, principal, items), next_cursor=next_cursor)


@router.post("/projects/{project_id}/memory/items/move", openapi_extra=openapi.SESSION_ONLY)
async def move_imported_items(
    project_id: uuid.UUID, payload: MoveImportedItems, principal: PrincipalDep, session: SessionDep
) -> ItemsMoved:
    """Move matching imports and their complete trees and facts in one transaction (editors)."""
    moved = await moves.move_imported_items(session, principal, project_id, payload)
    await session.commit()
    return ItemsMoved(moved=moved)


@router.post("/memory/items", status_code=status.HTTP_201_CREATED)
async def create_memory_item(
    payload: ItemCreate, principal: PrincipalDep, session: SessionDep
) -> MemoryItemOut:
    """Write a note or a fact (editors). Token-authored facts follow the project review mode.

    A fact lives in the project of its evidence and takes the highest level
    among it; evidence from more than one project is refused.
    """
    if payload.kind == "fact":
        item = await service.create_fact(
            session,
            principal,
            body=payload.body,
            title=payload.title,
            evidence_ids=payload.evidence_ids,
            project_id=payload.project_id,
            level_rank=payload.level_rank,
            labels=payload.labels,
        )
    else:
        item = await service.create_note(
            session,
            principal,
            project_id=payload.project_id,
            title=payload.title,
            body=payload.body,
            level_rank=payload.level_rank,
            url=payload.url,
            labels=payload.labels,
        )
    await session.commit()
    return await _item_out(session, principal, item)


@router.get("/memory/items/{item_id}")
async def get_memory_item(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MemoryItemDetail:
    """One item with its evidence (a fact) or the facts derived from it (a source or a page).

    Related items the caller cannot access are a single `restricted`
    placeholder with no title, excerpt or count.
    """
    item = await access.get_readable(session, principal, item_id, review=True)
    parent = None
    if item.parent_id is not None:
        references = await access.resolve_references(session, principal, [item.parent_id])
        parent = RelatedItem.of(references[item.parent_id])
    evidence, facts = [], []
    if item.kind is MemoryKind.FACT:
        evidence = (await access.evidence_of(session, principal, [item.id]))[item.id]
    else:
        facts = await access.facts_of(session, principal, item.id)
    [author] = await people.authors(session, principal, [item])
    return MemoryItemDetail.of(
        item,
        author_name=author,
        parent_shown=parent is not None and parent.state is ReferenceState.AVAILABLE,
        body=item.body,
        body_format=item.body_format,
        parent=parent,
        can=ItemCan(**await access.abilities(session, principal, item)),
        evidence=[RelatedItem.of_evidence(reference) for reference in evidence],
        facts=[RelatedItem.of(reference) for reference in facts],
        rule_names=await _rule_names(session, principal, [item]),
    )


@router.patch("/memory/items/{item_id}")
async def update_memory_item(
    item_id: uuid.UUID, payload: ItemUpdate, principal: PrincipalDep, session: SessionDep
) -> MemoryItemOut:
    """Edit a note, an ingested item or a fact (editors).

    Imported items are changed in their source. Editing a verified fact clears
    its verification. In queue projects, token edits to approved fact text
    send the fact back for review.
    """
    item = await service.update_item(
        session, principal, item_id, payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return await _item_out(session, principal, item)


@router.get("/memory/items/{item_id}/level-change")
async def preview_memory_item_level(
    item_id: uuid.UUID, level_rank: int, principal: PrincipalDep, session: SessionDep
) -> AudienceOut:
    """How many people could read the item at another level. Changes nothing."""
    change = await service.preview_level_change(session, principal, item_id, level_rank)
    return AudienceOut.of(change)


@router.put("/memory/items/{item_id}/level")
async def change_memory_item_level(
    item_id: uuid.UUID, payload: MemoryLevelUpdate, principal: PrincipalDep, session: SessionDep
) -> LevelChangeOut:
    """Raise the level (editors, within their clearance) or, with `lowering`, lower it.

    Lowering widens the audience: it must be asked explicitly, is recorded in
    the audit log and answers with how many more people can read the item. A
    fact never goes below its evidence.
    """
    change_level = service.lower_level if payload.lowering else service.raise_level
    change = await change_level(session, principal, item_id, payload.level_rank)
    await session.commit()
    [item] = await _items_out(session, principal, [change.item])
    return LevelChangeOut(item=item, audience=AudienceOut.of(change.audience))


@router.put("/memory/items/{item_id}/verified", responses=responses(409))
async def set_memory_item_verified(
    item_id: uuid.UUID, payload: VerifiedUpdate, principal: PrincipalDep, session: SessionDep
) -> MemoryItemOut:
    """Mark a fact as confirmed by a human, or take the mark back (browser session only)."""
    fact = await service.set_verified(
        session, principal, item_id, payload.verified, summary_revision=payload.summary_revision
    )
    await session.commit()
    return await _item_out(session, principal, fact)


async def _fact_summary(
    session: AsyncSession, principal: permissions.Principal, item_id: uuid.UUID
) -> SummaryOut:
    """The fact as a summary, read in one snapshot under the caller's access as it is then."""
    await derivations.snapshot(session)
    if not await still_valid(session, principal):
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "auth.required", "Not authenticated")
    item = await access.get_readable(session, principal, item_id, review=True)
    if item.kind is not MemoryKind.FACT:
        raise RuleViolation("Only a fact is read here: read a page's from the page")
    return SummaryOut.of(item.id, await derivations.summary(session, principal, item.id))


async def _manageable_fact(
    session: AsyncSession, principal: permissions.Principal, item_id: uuid.UUID, verb: str
) -> MemoryItem:
    item, _ = await access.get_manageable(session, principal, item_id)
    if item.kind is not MemoryKind.FACT:
        raise RuleViolation(f"Only a fact is {verb} here: do it from the page")
    return item


@router.get("/memory/items/{item_id}/summary")
async def get_memory_item_summary(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """A fact as a summary: its evidence the caller reads, whether someone asked for a redo,
    and whether the evidence changed after it was written. A page's is
    `GET /pages/{page_id}/summary`."""
    return await _fact_summary(session, principal, item_id)


@router.put("/memory/items/{item_id}/summary/sources", responses=responses(404, 409, 422))
async def set_memory_item_sources(
    item_id: uuid.UUID, payload: SummarySourcesUpdate, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """Correct what a fact was derived from: its evidence (editors; agents may too). Every
    item must be a source or a page the caller reads, in the fact's project, of no other
    audience and at or below its level. Evidence the caller cannot read is kept. With
    `revision`, refused (409) when the fact changed since it was read. A page's are set with
    `PUT /pages/{page_id}/summary/sources`."""
    await service.set_evidence(
        session, principal, item_id, payload.source_ids, revision=payload.revision
    )
    await session.commit()
    return await _fact_summary(session, principal, item_id)


@router.post("/memory/items/{item_id}/redo")
async def request_memory_item_redo(
    item_id: uuid.UUID, payload: RedoRequest, principal: PrincipalDep, session: SessionDep
) -> SummaryOut:
    """Flag a fact as needing a redo (editors; agents may too). A signal, never a
    verification: every reader sees it until the fact is rewritten or a person confirms it.
    A page is flagged with `POST /pages/{page_id}/summary/redo`."""
    item = await _manageable_fact(session, principal, item_id, "flagged")
    derivations.request_redo(item, principal, payload.note, agent=principal.token_id is not None)
    await session.commit()
    return await _fact_summary(session, principal, item_id)


@router.post(
    "/memory/items/{item_id}/confirm",
    openapi_extra=openapi.SESSION_ONLY,
    responses=responses(409),
)
async def confirm_memory_item(
    item_id: uuid.UUID,
    payload: SummaryConfirm,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SummaryOut:
    """Confirm a fact still holds against its evidence as it is now (editors, browser
    session): the redo request and the changed evidence flag are cleared. Refused (409)
    when it changed since the person was shown `revision`."""
    item = await _manageable_fact(session, principal, item_id, "confirmed")
    await derivations.confirm(session, item, principal=principal, revision=payload.revision)
    await session.commit()
    return await _fact_summary(session, principal, item_id)


@router.delete("/memory/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def trash_memory_item(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Move an item to the trash (editors). It is removed for good after the retention."""
    await service.trash_item(session, principal, item_id)
    await session.commit()


@router.post("/memory/items/{item_id}/restore")
async def restore_memory_item(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MemoryItemOut:
    """Take an item out of the trash with what went there with it (editors)."""
    item = await service.restore_item(session, principal, item_id)
    await session.commit()
    return (await _items_out(session, principal, [item]))[0]


@router.get("/memory/trash")
async def list_memory_trash(
    filters: Annotated[PageFilters, Query()], principal: PrincipalDep, session: SessionDep
) -> MemoryPage:
    """The trash of the projects the caller can edit, most recently deleted first."""
    scope = permissions.access_scope_cte(
        principal, workspace_id=filters.workspace_id, project_id=filters.project_id
    )
    stmt = (
        select(MemoryItem)
        .join(scope, access.manageable(principal, scope))
        # The mirror of a page is restored by restoring the page.
        .where(MemoryItem.trashed_at.is_not(None), MemoryItem.kind != MemoryKind.PAGE)
    )
    items, next_cursor = await _page(
        session, stmt, MemoryItem.trashed_at, filters.cursor, filters.limit
    )
    return MemoryPage(items=await _items_out(session, principal, items), next_cursor=next_cursor)


# --- Review -----------------------------------------------------------------


def _review_inbox(
    principal: permissions.Principal,
    workspace_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    *,
    require_evidence: bool = False,
) -> tuple[Select[tuple[MemoryItem]], ColumnElement]:
    """The entries of the review inbox the caller manages, and when each was last raised."""
    scope = permissions.access_scope_cte(
        principal, workspace_id=workspace_id, project_id=project_id
    )
    open_reports = (
        select(MemoryReport.created_at)
        .where(MemoryReport.item_id == MemoryItem.id, MemoryReport.status == ReportStatus.OPEN)
        .correlate(MemoryItem)
    )
    reported_at = open_reports.order_by(MemoryReport.created_at.desc()).limit(1).scalar_subquery()
    # What waits is found first, by its indexes: either condition on each item, together, would
    # read every item of the projects.
    waiting = aliased(MemoryItem)
    waits = union(
        select(waiting.id).where(waiting.review_status == ReviewStatus.PENDING),
        select(MemoryReport.item_id).where(MemoryReport.status == ReportStatus.OPEN),
    )
    stmt = (
        select(MemoryItem)
        .join(scope, access.manageable(principal, scope))
        .where(MemoryItem.trashed_at.is_(None), MemoryItem.id.in_(waits))
    )
    if require_evidence:
        stmt = stmt.where(access.evidence_readable(principal, scope))
    return stmt, func.coalesce(reported_at, MemoryItem.created_at)


@router.get("/memory/review")
async def list_memory_review(
    filters: Annotated[PageFilters, Query()], principal: PrincipalDep, session: SessionDep
) -> ReviewPage:
    """The review inbox of the projects the caller can edit, newest first.

    It holds the facts waiting for approval, with an excerpt of their evidence,
    and the items somebody reported as wrong or outdated. With `project_id`,
    only that project's: a project the caller cannot edit gives an empty inbox.
    """
    stmt, raised_at = _review_inbox(principal, filters.workspace_id, filters.project_id)
    items, next_cursor = await _page(session, stmt, raised_at, filters.cursor, filters.limit)
    item_ids = [item.id for item in items]
    shown = await _items_out(session, principal, items)
    evidence = await access.evidence_of(session, principal, item_ids)
    reports = list(
        await session.scalars(
            select(MemoryReport)
            .where(MemoryReport.item_id.in_(item_ids), MemoryReport.status == ReportStatus.OPEN)
            .order_by(MemoryReport.created_at, MemoryReport.id)
        )
    )
    return ReviewPage(
        items=[
            ReviewEntry(
                item=out,
                body=item.body,
                evidence=[RelatedItem.of_evidence(reference) for reference in evidence[item.id]],
                reports=[ReportOut.of(report) for report in reports if report.item_id == item.id],
            )
            for item, out in zip(items, shown, strict=True)
        ],
        next_cursor=next_cursor,
    )


@router.get("/memory/review/count")
async def count_memory_review(
    filters: Annotated[ScopeFilters, Query()], principal: PrincipalDep, session: SessionDep
) -> ReviewCount:
    """How many entries wait in the caller's review inbox, as the inbox lists them.

    Only what the caller manages is counted, so the number says nothing about
    what they cannot see. It stops at the cap.
    """
    stmt, _ = _review_inbox(principal, filters.workspace_id, filters.project_id)
    capped = stmt.with_only_columns(MemoryItem.id).limit(limits.REVIEW_COUNT_MAX).subquery()
    count = await session.scalar(select(func.count()).select_from(capped))
    return ReviewCount(count=count or 0)


@router.post("/memory/items/{item_id}/review", responses=responses(409))
async def review_memory_fact(
    item_id: uuid.UUID, payload: ReviewRequest, principal: PrincipalDep, session: SessionDep
) -> MemoryItemOut:
    """Approve or reject a fact (editors).

    Approving with changes to the text needs a browser session.
    """
    fact = await service.review_fact(
        session,
        principal,
        item_id,
        payload.decision,
        review_revision=payload.review_revision,
        **payload.model_dump(include={"title", "body"}, exclude_unset=True),
    )
    await session.commit()
    return await _item_out(session, principal, fact)


@router.post("/memory/review/decisions")
async def review_memory_facts(
    payload: ReviewBatch, principal: PrincipalDep, session: SessionDep
) -> ReviewBatchResult:
    """Decide several facts at once. Each decision succeeds or fails on its own."""
    results = []
    for decision in payload.decisions:
        try:
            async with session.begin_nested():
                fact = await service.review_fact(
                    session,
                    principal,
                    decision.item_id,
                    decision.decision,
                    review_revision=decision.review_revision,
                    safe_only=payload.safe_only,
                    **decision.model_dump(include={"title", "body"}, exclude_unset=True),
                )
        except HTTPException as exc:
            results.append(
                ReviewBatchOutcome(item_id=decision.item_id, ok=False, error=str(exc.detail))
            )
        else:
            results.append(
                ReviewBatchOutcome(
                    item_id=decision.item_id,
                    ok=True,
                    item=await _item_out(session, principal, fact),
                )
            )
    await session.commit()
    return ReviewBatchResult(results=results)


@router.post("/memory/items/{item_id}/reports", status_code=status.HTTP_201_CREATED)
async def report_memory_item(
    item_id: uuid.UUID, payload: ReportCreate, principal: PrincipalDep, session: SessionDep
) -> ReportOut:
    """Tell the editors that an item or a fact is wrong or outdated."""
    report = await service.report_item(
        session, principal, item_id, reason=payload.reason, note=payload.note
    )
    await session.commit()
    return ReportOut.of(report)


@router.post("/memory/reports/{report_id}/resolve")
async def resolve_memory_report(
    report_id: uuid.UUID, payload: ReportResolve, principal: PrincipalDep, session: SessionDep
) -> ReportOut:
    """Close a report once the item is fixed, or dismiss it (editors)."""
    report = await service.resolve_report(session, principal, report_id, payload.resolution)
    await session.commit()
    return ReportOut.of(report)


# --- Ingest -----------------------------------------------------------------


def _source_item(payload: IngestItem) -> SourceItem:
    return SourceItem(
        external_id=payload.external_id,
        type=payload.item_type,
        title=payload.title,
        body=payload.body,
        url=payload.url,
        metadata=payload.metadata,
    )


@router.post(
    "/ingest",
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    responses={200: {"description": "The external id was ingested before: see `outcome`."}},
)
async def ingest_item(
    payload: IngestRequest, response: Response, principal: PrincipalDep, session: SessionDep
) -> IngestResult:
    """Push a text into the memory of a project (editors, with a session or a read-write token).

    The text is stored as a source item and treated as untrusted data.
    """
    result = await service.ingest(
        session,
        principal,
        project_id=payload.project_id,
        item=_source_item(payload),
        level_rank=payload.level_rank,
        client_name=payload.client_name,
    )
    await session.commit()
    if result.outcome is not UpsertOutcome.CREATED:
        response.status_code = status.HTTP_200_OK
    return IngestResult(
        outcome=result.outcome, item=await _item_out(session, principal, result.item)
    )


@router.post("/ingest/batch", tags=["ingest"])
async def ingest_items(
    payload: IngestBatch, principal: PrincipalDep, session: SessionDep
) -> IngestBatchResult:
    """Push up to 100 texts at once. All of them are stored, or none."""
    results = []
    for index, item in enumerate(payload.items):
        try:
            result = await service.ingest(
                session,
                principal,
                project_id=item.project_id,
                item=_source_item(item),
                level_rank=item.level_rank,
                client_name=payload.client_name,
            )
        except HTTPException as exc:
            raise HTTPException(exc.status_code, f"Item {index}: {exc.detail}") from None
        results.append(
            IngestResult(
                outcome=result.outcome, item=await _item_out(session, principal, result.item)
            )
        )
    await session.commit()
    return IngestBatchResult(results=results)


# --- Personal memory --------------------------------------------------------


async def _personal_out(session: AsyncSession, items: list[MemoryItem]) -> list[PersonalMemoryOut]:
    found = await session.execute(
        select(Workspace.id, Workspace.name).where(
            Workspace.id.in_({item.workspace_id for item in items})
        )
    )
    names: dict[uuid.UUID, str] = {row.id: row.name for row in found}
    return [
        PersonalMemoryOut(
            id=item.id,
            workspace_id=item.workspace_id,
            workspace_name=names.get(item.workspace_id, ""),
            text=item.body,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
        for item in items
    ]


@router.get("/me/memory", openapi_extra=openapi.SESSION_ONLY)
async def list_personal_memory(
    principal: PrincipalDep, session: SessionDep, workspace_id: uuid.UUID | None = None
) -> list[PersonalMemoryOut]:
    """What Syna remembers about you, oldest first: only you read it, and Ask uses it only
    for your own questions, in its workspace."""
    permissions.ensure_browser_session(principal)
    return await _personal_out(session, await personal.entries(session, principal, workspace_id))


@router.post(
    "/me/memory",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=openapi.SESSION_ONLY,
    responses=responses(409, 422),
)
async def add_personal_memory(
    payload: PersonalMemoryCreate, principal: PrincipalDep, session: SessionDep
) -> PersonalMemoryOut:
    """Ask Syna to remember something about you in a workspace."""
    permissions.ensure_browser_session(principal)
    item = await personal.add(session, principal, payload.workspace_id, payload.text)
    await session.commit()
    return (await _personal_out(session, [item]))[0]


@router.patch(
    "/me/memory/{item_id}", openapi_extra=openapi.SESSION_ONLY, responses=responses(404, 422)
)
async def update_personal_memory(
    item_id: uuid.UUID, payload: PersonalMemoryUpdate, principal: PrincipalDep, session: SessionDep
) -> PersonalMemoryOut:
    permissions.ensure_browser_session(principal)
    item = await personal.update(session, principal, item_id, payload.text)
    await session.commit()
    return (await _personal_out(session, [item]))[0]


@router.delete(
    "/me/memory/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=openapi.SESSION_ONLY,
    responses=responses(404),
)
async def delete_personal_memory(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> None:
    """Forget something Syna remembered about you, for good."""
    permissions.ensure_browser_session(principal)
    await personal.delete(session, principal, item_id)
    await session.commit()
