"""Searching the memory: :func:`search` for people, :func:`retrieve` for grounded answers.

How a query runs
----------------
1. The target workspaces are the caller's (``permissions.workspace_scope``),
   narrowed by ``workspace_ids``.
2. Full text: the chunks matching the query (``syna.search.text``), ranked by
   ``ts_rank``, best 200. A typed search needs every word. A question
   (``match="any"``: answers, the agent server) needs any of its meaningful
   words, ranked by how rare and how frequent they are (:func:`_any_word_candidates`).
3. Vectors: for each embedding model among the target workspaces, the query is
   embedded once through ``syna.llm.embed`` and compared, by cosine distance,
   with the chunks of those workspaces embedded by that same model and
   dimensions, best 200. Without a model, or when the provider fails, this step
   is skipped and the response says ``mode="text"``. The provider may take
   seconds: afterwards every candidate is read again through the caller's
   current access (and the current ceiling), and only what is still readable
   goes on.
4. Reciprocal rank fusion: a chunk scores ``sum(1 / (60 + rank))`` over the
   lists it appears in, plus a boost when the item's title is the query or
   contains all its words. Items are ranked by their best chunk, which also
   gives the snippet.

Every SQL statement joins ``memory_items`` to the caller's access scope through
``syna.memory.access.readable``: project, level, audience, token limits, trash
and review status apply inside the query, read from the items at that moment.
Nothing a caller cannot read reaches ranking, counts, facets or snippets. The
last statement of a search reads every ranked item once more, and the hits,
the facets, their labels and the cursor are all derived from that one read.

Pages of results are positions in the fused list (at most a few hundred
items); the cursor is tied to the query and its filters, and the next page is
computed again with the caller's access at that time.
"""

import asyncio
import base64
import dataclasses
import hashlib
import json
import math
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import (
    CTE,
    Boolean,
    ColumnElement,
    Float,
    Integer,
    Select,
    String,
    Uuid,
    and_,
    case,
    cast,
    column,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    text,
    true,
    union_all,
    values,
)
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, llm, permissions
from syna.contradictions.service import (
    Disagreement,
    disagreements,
    disagreements_query,
    newer_first,
    told,
    told_by_fact,
)
from syna.db import local_setting
from syna.errors import DatabaseBusy
from syna.extensions import registry
from syna.llm import settings as llm_settings
from syna.memory import access, derivations
from syna.memory.models import (
    WHITEBOARD_SOURCE_TYPE,
    FactOrigin,
    MemoryItem,
    MemoryKind,
    Mirrored,
    mirrored,
)
from syna.pages.models import Page, PageKind, VerificationState, written_by
from syna.pages.verification import state_column
from syna.permissions import Principal, Role
from syna.search.models import MemoryChunk, Vector
from syna.search.text import (
    QuestionTerms,
    SnippetPart,
    Term,
    chunk_text,
    document_vector,
    excluded_words,
    fold,
    prefix_query,
    query_terms,
    question_terms,
    same_text,
    snippet,
    term_query,
    text_query,
    title_matches,
    without_excluded,
)
from syna.whiteboards.models import Whiteboard
from syna.workspaces import people
from syna.workspaces.models import Project, ProjectVisibility, Workspace
from syna.workspaces.settings import get_settings

__all__ = [
    "Facet",
    "Facets",
    "InvalidCursor",
    "Match",
    "Readable",
    "RetrievedChunk",
    "Rewritten",
    "SearchFilters",
    "SearchHit",
    "SearchResults",
    "SnippetPart",
    "Suggestion",
    "readable_now",
    "readable_now_shared",
    "retrieve",
    "retrieve_shared",
    "search",
    "suggest",
]

RRF_K = 60
ANSWER_MIN_SCORE = 1 / (RRF_K + 20)
ANSWER_RELATIVE_FLOOR = 1 / 3
TEXT_CANDIDATES = 200
VECTOR_CANDIDATES = 200
# Cosine distance beyond which a neighbour is noise rather than a match (with
# text-embedding-3-small, related texts measure about 0.55, unrelated ones 0.8 and more).
MAX_VECTOR_DISTANCE = 0.75
EXACT_TITLE_BOOST = 2 / (RRF_K + 1)
TITLE_BOOST = 1 / (RRF_K + 1)
MAX_QUERY_LENGTH = 500
# Search falls back to full text rather than wait longer for the provider.
QUERY_EMBEDDING_TIMEOUT = 8.0

# How many times a search with contradictions reads its page again when what it is told of
# the hits changes while it is read (see ``search``).
_READS = 3

# Any-word matching of questions (see ``_any_word_candidates``).
# Readable chunks sampled to tell rare terms from common ones.
ANY_SAMPLE = 10_000
# A term found in more than this share of the sample is common, once the sample is this large.
COMMON_SHARE = 0.25
COMMON_MIN_SAMPLE = 8
MIN_TERM_WEIGHT = 0.1
# Chunks with the best coverage that are ranked in full.
ANY_POOL = 1000
# How soon repeating a term stops adding, and how much a long chunk is worth less than a
# short one with the same words. Measured with ``scripts/bench_search.py``.
FREQUENCY_SATURATION = 0.25
LENGTH_WEIGHT = 0.6
NEARNESS_WEIGHT = 0.5
MAX_PAIRED_TERMS = 6
# A chunk must cover at least this share of what the best chunk covers.
COVERAGE_FLOOR = 0.5

Mode = Literal["hybrid", "text"]
# Which words a chunk must contain: every word (typed searches) or any meaningful one
# (questions in natural language, ranked by how much of the question they cover).
Match = Literal["all", "any"]
# Why a search ran on full text only.
Notice = Literal["no_model", "provider_error"]


class InvalidCursor(HTTPException):
    def __init__(self) -> None:
        super().__init__(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid cursor")


@dataclass(frozen=True, slots=True)
class SearchFilters:
    kinds: tuple[MemoryKind, ...] = ()
    source_types: tuple[str, ...] = ()
    connection_id: uuid.UUID | None = None
    author_user_id: uuid.UUID | None = None
    # What this person wrote: the items they are the author of, and the mirrors of the pages
    # they created or edited (``syna.pages.models.written_by``).
    written_by_user_id: uuid.UUID | None = None
    # The author's name in the source, compared without case.
    author: str | None = None
    # On ``occurred_at``: since inclusive, until exclusive.
    since: datetime | None = None
    until: datetime | None = None
    # Facts a person confirmed.
    verified_only: bool = False
    # Facts nobody confirmed.
    unverified_only: bool = False
    item_types: tuple[str, ...] = ()
    # The items replying to this one.
    parent_id: uuid.UUID | None = None
    # Exactly this confidentiality level.
    level_rank: int | None = None
    min_level_rank: int | None = None
    max_level_rank: int | None = None
    exclude_page_id: uuid.UUID | None = None
    unrestricted_audience: bool = False
    database_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class SearchHit:
    item_id: uuid.UUID
    chunk_id: uuid.UUID
    kind: MemoryKind
    workspace_id: uuid.UUID
    workspace_name: str
    project_id: uuid.UUID
    project_name: str
    title: str | None
    url: str | None
    # Set for the mirror of a page or of a whiteboard: what to open.
    page_id: uuid.UUID | None
    whiteboard_id: uuid.UUID | None
    source_type: str
    item_type: str
    level_rank: int
    # Restricted to the participants of a conversation the caller is part of.
    private: bool
    author_name: str | None
    occurred_at: datetime
    origin: FactOrigin | None
    verified: bool
    snippet: list[SnippetPart]
    score: float
    # The emoji of the page the hit mirrors.
    icon: str | None = None
    # The private audience it is restricted to, when ``private``.
    audience_id: uuid.UUID | None = None
    page_verification: VerificationState | None = None
    # Open contradictions of a fact the caller can read both sides of (see ``flag_disagreements``).
    disagreements: tuple[Disagreement, ...] = ()
    # A fact or a page as a summary: its readable sources and whether it may no longer hold.
    summary: derivations.Shown | None = None
    # The text was read from a scan or a photo.
    from_scan: bool = False


@dataclass(frozen=True, slots=True)
class Facet:
    value: str
    count: int
    # The name of a project or a workspace.
    label: str | None = None


@dataclass(frozen=True, slots=True)
class Facets:
    """Number of results of each kind, source, project and workspace, over all pages."""

    kinds: list[Facet] = field(default_factory=list)
    source_types: list[Facet] = field(default_factory=list)
    projects: list[Facet] = field(default_factory=list)
    workspaces: list[Facet] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SearchResults:
    hits: list[SearchHit]
    mode: Mode
    notice: Notice | None
    next_cursor: str | None
    facets: Facets


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """A passage to ground an answer on, with what a citation needs."""

    # None for a passage rebuilt for its readers, which is no chunk of those stored.
    chunk_id: uuid.UUID | None
    item_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    kind: MemoryKind
    title: str | None
    text: str
    url: str | None
    page_id: uuid.UUID | None
    whiteboard_id: uuid.UUID | None
    source_type: str
    item_type: str
    level_rank: int
    origin: FactOrigin | None
    verified: bool
    occurred_at: datetime
    score: float
    page_verification: VerificationState | None = None
    input_ids: tuple[uuid.UUID, ...] = ()


# --- Candidates -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Candidate:
    chunk_id: uuid.UUID
    item_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    kind: MemoryKind
    source_type: str
    title: str | None
    external_id: str | None

    @property
    def id(self) -> uuid.UUID:
        return self.item_id


_CANDIDATE_COLUMNS = (
    MemoryChunk.id.label("chunk_id"),
    MemoryItem.id.label("item_id"),
    MemoryItem.workspace_id,
    MemoryItem.project_id,
    MemoryItem.kind,
    MemoryItem.source_type,
    MemoryItem.title,
    MemoryItem.external_id,
)


def _candidate(row) -> _Candidate:
    return _Candidate(
        row.chunk_id,
        row.item_id,
        row.workspace_id,
        row.project_id,
        row.kind,
        row.source_type,
        row.title,
        row.external_id,
    )


async def _workspaces(
    session: AsyncSession,
    principal: Principal,
    workspace_ids: Sequence[uuid.UUID] | None,
    project_ids: Sequence[uuid.UUID] | None = None,
    database_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
) -> list[Workspace]:
    """The workspaces searched: reachable, named, and owning a named project the caller reads.

    Only they choose the embedding models the query is sent to: a search of one
    project or database never reaches the provider of another workspace, and a
    project the caller cannot read is searched like one that does not exist.
    """
    reachable = permissions.workspace_scope(principal).subquery()
    stmt = select(Workspace).where(Workspace.id.in_(select(reachable.c.workspace_id)))
    if workspace_ids is not None:
        stmt = stmt.where(Workspace.id.in_(list(workspace_ids)))
    if project_ids is not None:
        readable = permissions.access_scope(principal).subquery()
        stmt = stmt.where(
            Workspace.id.in_(
                select(readable.c.workspace_id).where(readable.c.project_id.in_(list(project_ids)))
            )
        )
    if connection_id is not None:
        items = (
            access.readable_items(principal)
            .with_only_columns(MemoryItem.workspace_id)
            .where(MemoryItem.connection_id == connection_id)
        )
        if project_ids is not None:
            items = items.where(MemoryItem.project_id.in_(project_ids))
        stmt = stmt.where(Workspace.id.in_(items))
    if database_id is not None:
        # Only a database the caller sees: one it cannot is searched like one that does not exist.
        scope = permissions.access_scope_cte(principal)
        stmt = stmt.where(
            Workspace.id.in_(
                select(Page.workspace_id)
                .join(
                    scope,
                    permissions.content_visible(
                        principal,
                        scope,
                        Page.project_id,
                        Page.level_rank,
                        audience_id=Page.audience_id,
                    ),
                )
                .where(
                    Page.id == database_id,
                    Page.kind == PageKind.DATABASE,
                    Page.trashed_at.is_(None),
                    Page.project_id.in_(list(project_ids)) if project_ids is not None else true(),
                )
            )
        )
    return list(await session.scalars(stmt.order_by(Workspace.id)))


def _external_uuid() -> ColumnElement:
    return case(
        (func.pg_input_is_valid(MemoryItem.external_id, "uuid"), cast(MemoryItem.external_id, Uuid))
    )


def _filtered(stmt: Select, filters: SearchFilters) -> Select:
    if filters.kinds:
        stmt = stmt.where(MemoryItem.kind.in_(filters.kinds))
    if filters.source_types:
        stmt = stmt.where(MemoryItem.source_type.in_(filters.source_types))
    if filters.connection_id is not None:
        stmt = stmt.where(MemoryItem.connection_id == filters.connection_id)
    if filters.author_user_id is not None:
        stmt = stmt.where(MemoryItem.author_user_id == filters.author_user_id)
    if filters.author is not None:
        stmt = stmt.where(func.lower(MemoryItem.author_name) == filters.author.lower())
    if filters.since is not None:
        stmt = stmt.where(MemoryItem.occurred_at >= filters.since)
    if filters.until is not None:
        stmt = stmt.where(MemoryItem.occurred_at < filters.until)
    # A verified summary flagged since counts as unverified, as Ask cites it.
    if filters.verified_only:
        stmt = stmt.where(
            MemoryItem.kind == MemoryKind.FACT,
            MemoryItem.verified.is_(True),
            ~derivations.flagged(),
        )
    if filters.unverified_only:
        stmt = stmt.where(
            MemoryItem.kind == MemoryKind.FACT,
            or_(MemoryItem.verified.is_(False), derivations.flagged()),
        )
    if filters.item_types:
        stmt = stmt.where(MemoryItem.item_type.in_(filters.item_types))
    if filters.parent_id is not None:
        stmt = stmt.where(MemoryItem.parent_id == filters.parent_id)
    if filters.database_id is not None:
        rows = select(Page.id).where(
            Page.parent_id == filters.database_id, Page.kind == PageKind.ROW
        )
        stmt = stmt.where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
            _external_uuid().in_(rows),
        )
    if filters.level_rank is not None:
        stmt = stmt.where(MemoryItem.level_rank == filters.level_rank)
    if filters.min_level_rank is not None:
        stmt = stmt.where(MemoryItem.level_rank >= filters.min_level_rank)
    if filters.max_level_rank is not None:
        stmt = stmt.where(MemoryItem.level_rank <= filters.max_level_rank)
    if filters.exclude_page_id is not None:
        stmt = stmt.where(
            or_(
                MemoryItem.kind != MemoryKind.PAGE,
                MemoryItem.external_id.is_distinct_from(str(filters.exclude_page_id)),
            )
        )
    if filters.unrestricted_audience:
        stmt = stmt.where(MemoryItem.audience_id.is_(None))
    return stmt


def _within_ceiling(
    workspaces: list[Workspace],
    workspace_id: ColumnElement[uuid.UUID] = MemoryItem.workspace_id,
    level_rank: ColumnElement[int] = MemoryItem.level_rank,
) -> ColumnElement[bool]:
    """Items each workspace allows to send to an external model provider."""
    conditions = []
    for workspace in workspaces:
        ceiling = get_settings(workspace).external_processing_max_rank
        condition = workspace_id == workspace.id
        if ceiling is not None:
            condition = and_(condition, level_rank <= ceiling)
        conditions.append(condition)
    return or_(*conditions)


def _written_by(
    visibility: "_Visibility", user_id: uuid.UUID, ceilings: list[Workspace] | None
) -> ColumnElement[bool]:
    """What the person wrote: the items they are the author of, and the mirrors of the pages
    they created or wrote in (``syna.pages.models.written_by``), known from a contribution
    only at a level the readers read and, given to a model, within the ceiling."""

    def seen(level_rank: ColumnElement[int]) -> ColumnElement[bool]:
        conditions = [
            permissions.content_visible(p, visibility.scope, Page.project_id, level_rank)
            for p in visibility.principals
        ]
        if ceilings is not None:
            conditions.append(_within_ceiling(ceilings, Page.workspace_id, level_rank))
        return and_(*conditions)

    pages_written = select(Page.id).where(written_by(user_id, seen))
    return or_(
        MemoryItem.author_user_id == user_id,
        and_(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
            _external_uuid().in_(pages_written),
        ),
    )


@dataclass(frozen=True, slots=True)
class _Visibility:
    """The scope ``memory_items`` is joined to and the join condition that decides what is read."""

    scope: CTE
    condition: ColumnElement[bool]
    principals: tuple[Principal, ...]


def _visibility(principal: Principal) -> _Visibility:
    scope = permissions.access_scope_cte(principal)
    return _Visibility(scope, access.readable(principal, scope), (principal,))


def _page_verification(visibility: _Visibility) -> ColumnElement:
    """The current status of a document behind a readable mirror, if still accessible."""
    scope = visibility.scope
    return (
        select(state_column())
        .where(
            MemoryItem.kind == MemoryKind.PAGE,
            MemoryItem.source_type != WHITEBOARD_SOURCE_TYPE,
            Page.id == _external_uuid(),
            Page.project_id == MemoryItem.project_id,
            Page.workspace_id == MemoryItem.workspace_id,
            Page.level_rank <= MemoryItem.level_rank,
            Page.trashed_at.is_(None),
            Page.kind == PageKind.DOC,
            *(
                permissions.content_visible(
                    p, scope, Page.project_id, Page.level_rank, audience_id=Page.audience_id
                )
                for p in visibility.principals
            ),
        )
        .correlate(MemoryItem, scope)
        .scalar_subquery()
    )


async def page_verifications(
    session: AsyncSession, principal: Principal, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, VerificationState]:
    if not item_ids:
        return {}
    visibility = _visibility(principal)
    rows = await session.execute(
        select(MemoryItem.id, _page_verification(visibility))
        .join(visibility.scope, visibility.condition)
        .where(MemoryItem.id.in_(item_ids), MemoryItem.kind == MemoryKind.PAGE)
    )
    return {item_id: VerificationState(state) for item_id, state in rows if state is not None}


def _readable_chunks(
    visibility: _Visibility,
    columns: Sequence[ColumnElement],
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    within_ceiling: bool,
) -> Select:
    """Chunks of the readable items in the target workspaces, filtered."""
    stmt = (
        select(*columns)
        .select_from(MemoryChunk)
        .join(MemoryItem, MemoryItem.id == MemoryChunk.item_id)
        .join(visibility.scope, visibility.condition)
        .where(MemoryItem.workspace_id.in_([workspace.id for workspace in workspaces]))
    )
    if project_ids is not None:
        stmt = stmt.where(MemoryItem.project_id.in_(list(project_ids)))
    if within_ceiling:
        stmt = stmt.where(_within_ceiling(workspaces))
    if filters.written_by_user_id is not None:
        stmt = stmt.where(
            _written_by(
                visibility, filters.written_by_user_id, workspaces if within_ceiling else None
            )
        )
    return _filtered(stmt, filters)


@dataclass(frozen=True, slots=True)
class Rewritten:
    """A query a model wrote from earlier answers (a follow-up made standalone).

    It may carry content of ``workspace_id`` up to ``level_rank``: it is embedded
    only by that workspace's provider, within its ceiling. Other workspaces are
    searched by meaning with ``words``, what the person typed.
    """

    words: str
    workspace_id: uuid.UUID
    level_rank: int


@dataclass(frozen=True, slots=True)
class _QueryVector:
    model: str
    dimensions: int
    workspace_ids: list[uuid.UUID]
    vector: list[float]


def _embedding_jobs(
    groups: list[list[uuid.UUID]],
    query: str,
    rewritten: Rewritten | None,
    ceilings: dict[uuid.UUID, int | None],
) -> list[tuple[str, list[uuid.UUID], int]]:
    """What each group of workspaces sharing a model embeds: text, workspaces, level."""
    if rewritten is None:
        # The query is the caller's own text, not content of a level.
        return [(query, workspace_ids, 0) for workspace_ids in groups]
    jobs = []
    origin, words = rewritten.workspace_id, _clean(rewritten.words)
    ceiling = ceilings.get(origin)
    for workspace_ids in groups:
        if origin in workspace_ids and (ceiling is None or rewritten.level_rank <= ceiling):
            jobs.append((query, [origin], rewritten.level_rank))
            workspace_ids = [
                workspace_id for workspace_id in workspace_ids if workspace_id != origin
            ]
        if workspace_ids and words:
            jobs.append((words, workspace_ids, 0))
    return jobs


async def _query_vectors(
    session: AsyncSession,
    user_id: uuid.UUID | None,
    query: str,
    workspaces: list[Workspace],
    rewritten: Rewritten | None = None,
) -> tuple[list[_QueryVector], Notice | None]:
    """Embed the query once per embedding model of the target workspaces."""
    groups: dict[tuple[str, str | None], list[uuid.UUID]] = {}
    for workspace in workspaces:
        try:
            model_config = await llm_settings.resolve(session, workspace, "embedding")
        except llm.NotConfigured:
            continue
        groups.setdefault((model_config.model, model_config.base_url), []).append(workspace.id)
    if not groups:
        return [], "no_model"
    ceilings = {
        workspace.id: get_settings(workspace).external_processing_max_rank
        for workspace in workspaces
    }
    vectors = []
    for embedded, workspace_ids, level_rank in _embedding_jobs(
        list(groups.values()), query, rewritten, ceilings
    ):
        try:
            embeddings = await asyncio.wait_for(
                llm.embed(
                    [embedded],
                    feature="search.query",
                    max_level_rank=level_rank,
                    workspace_id=workspace_ids[0],
                    user_id=user_id,
                ),
                QUERY_EMBEDDING_TIMEOUT,
            )
        except (llm.LlmError, TimeoutError):
            continue
        vectors.append(
            _QueryVector(
                embeddings.model, embeddings.dimensions, workspace_ids, embeddings.vectors[0]
            )
        )
    return vectors, None if vectors else "provider_error"


async def _text_candidates(session: AsyncSession, base: Select, query: str) -> list[_Candidate]:
    tsquery = select(text_query(literal(query))).scalar_subquery()
    rank = func.ts_rank(MemoryChunk.search_vector, tsquery, 1)
    rows = await session.execute(
        base.add_columns(rank.label("rank"))
        .where(MemoryChunk.search_vector.op("@@")(tsquery))
        .order_by(rank.desc(), MemoryChunk.id)
        .limit(TEXT_CANDIDATES)
    )
    return [_candidate(row) for row in rows]


def _tsquery(value: str) -> ColumnElement:
    return cast(literal(value), TSQUERY)


def _matches(tsquery: str) -> ColumnElement[bool]:
    return MemoryChunk.search_vector.op("@@", return_type=Boolean)(_tsquery(tsquery))


async def _term_queries(session: AsyncSession, terms: list[Term]) -> list[str]:
    """The ``tsquery`` of each term, in text form; empty for a term made of stop words only."""
    row = (await session.execute(select(*(cast(term_query(t), String) for t in terms)))).one()
    return list(row)


@dataclass(frozen=True, slots=True)
class _Weighted:
    query: str
    weight: float
    common: bool


def _holding(queries: Sequence[str], columns: Callable[[int], Sequence[ColumnElement]]) -> CTE:
    """The chunks that hold each term, one row for each, as the text index lists them.

    Found by the index alone: reading the text vector of every readable chunk instead is what
    takes the time of a search. What the caller cannot read is in here too, so this is only
    ever joined to the readable chunks, in the same statement.
    """
    return (
        union_all(
            *(
                select(MemoryChunk.id.label("chunk_id"), *columns(index)).where(_matches(query))
                for index, query in enumerate(queries)
            )
        )
        .cte("holding")
        .prefix_with("MATERIALIZED")
    )


async def _weighted(session: AsyncSession, base: Select, queries: list[str]) -> list[_Weighted]:
    """How rare each term is among a sample of the readable chunks, as an inverse frequency.

    The sample is taken from the same readable chunks as the candidates, so what
    the caller cannot read never weighs on the ranking.
    """
    holding = _holding(queries, lambda index: [literal(1 << index, Integer).label("term")])
    held = (
        select(holding.c.chunk_id, func.sum(holding.c.term).label("terms"))
        .group_by(holding.c.chunk_id)
        .subquery()
    )
    sample = base.with_only_columns(MemoryChunk.id).limit(ANY_SAMPLE).subquery()
    counts = (
        await session.execute(
            select(
                func.count(),
                *(
                    func.count().filter(held.c.terms.op("&")(literal_column(str(1 << index))) != 0)
                    for index in range(len(queries))
                ),
            ).select_from(sample.outerjoin(held, held.c.chunk_id == sample.c.id))
        )
    ).one()
    total, frequencies = counts[0], counts[1:]
    weighted = []
    for query, frequency in zip(queries, frequencies, strict=True):
        common = total >= COMMON_MIN_SAMPLE and frequency > COMMON_SHARE * total
        weight = max(math.log((total + 1) / (frequency + 0.5)), MIN_TERM_WEIGHT)
        weighted.append(_Weighted(query, weight, common))
    return weighted


def _any_of(queries: Sequence[str]) -> str:
    return " | ".join(f"( {query} )" for query in queries)


def _all_of(queries: Sequence[str]) -> str:
    return " & ".join(f"( {query} )" for query in queries)


async def _any_word_candidates(
    session: AsyncSession, base: Select, question: QuestionTerms
) -> list[_Candidate]:
    """Chunks matching any meaningful term of a question, best coverage first.

    A chunk scores what the terms it holds weigh (rarer terms weigh more), each by how often
    it is there, in the title above all, and by how long the chunk is; then how close
    together pairs of terms are (``ts_rank_cd`` over the pairs). A chunk matching only
    common terms is dropped unless it matches them all, and so is one covering much less of
    the question than the best chunk.
    """
    queries = [query for query in await _term_queries(session, question.terms) if query]
    if not queries:
        return []
    # The planner takes matching a text vector for a comparison of two numbers, and would read
    # and unpack those of the whole table for a word that is not rare.
    async with local_setting(session, "cpu_operator_cost", "1"):
        return await _best_covering(session, base, question, queries)


async def _best_covering(
    session: AsyncSession, base: Select, question: QuestionTerms, queries: list[str]
) -> list[_Candidate]:
    weighted = await _weighted(session, base, queries)
    total_weight = sum(term.weight for term in weighted)
    rare = [not term.common for term in weighted]
    holding = _holding(
        queries,
        lambda index: [
            literal(weighted[index].weight / total_weight, Float).label("weight"),
            literal(rare[index], Boolean).label("rare"),
        ],
    )
    covered = (
        select(holding.c.chunk_id, func.sum(holding.c.weight).label("coverage"))
        .group_by(holding.c.chunk_id)
        .having(func.bool_or(holding.c.rare) if any(rare) else func.count() == len(queries))
        .subquery()
    )
    vector = MemoryChunk.search_vector
    stmt = base.join(covered, covered.c.chunk_id == MemoryChunk.id).add_columns(
        vector.label("vector"),
        func.char_length(MemoryChunk.body).label("length"),
        covered.c.coverage,
    )
    if question.excluded:
        excluded = await _term_queries(session, [Term(word) for word in question.excluded])
        if any(excluded):
            stmt = stmt.where(~_matches(_any_of([query for query in excluded if query])))
    pool = stmt.order_by(covered.c.coverage.desc(), MemoryChunk.id).limit(ANY_POOL).subquery()

    # As BM25 does it, with the rank of PostgreSQL for the frequency: it counts the title more.
    mean = func.greatest(func.avg(pool.c.length).over(), 1)
    damping = FREQUENCY_SATURATION * (1 - LENGTH_WEIGHT + LENGTH_WEIGHT * pool.c.length / mean)
    frequencies = [func.ts_rank(pool.c.vector, _tsquery(term.query)) for term in weighted]
    score = sum(
        (
            literal(term.weight / total_weight, Float)
            * (1 + FREQUENCY_SATURATION)
            * frequency
            / (frequency + damping)
            for term, frequency in zip(weighted, frequencies, strict=True)
        ),
        start=literal(0.0, Float),
    )
    pairs = [_all_of(pair) for pair in combinations(queries[:MAX_PAIRED_TERMS], 2)]
    if pairs:
        nearness = func.ts_rank_cd(pool.c.vector, _tsquery(_any_of(pairs)))
        score = score + NEARNESS_WEIGHT * nearness / (nearness + 1)
    rows = (
        await session.execute(
            select(*(pool.c[column.key] for column in _CANDIDATE_COLUMNS), pool.c.coverage)
            .order_by(score.desc(), pool.c.chunk_id)
            .limit(TEXT_CANDIDATES)
        )
    ).all()
    if not rows:
        return []
    covers = max(row.coverage for row in rows)
    return [_candidate(row) for row in rows if row.coverage >= covers * COVERAGE_FLOOR]


async def _vector_candidates(
    session: AsyncSession, base: Select, query_vector: _QueryVector
) -> list[_Candidate]:
    dimensions = query_vector.dimensions
    # The literal dimensions let the planner use the partial index of the default size.
    distance = cast(MemoryChunk.embedding, Vector(dimensions)).op("<=>", return_type=Float)(
        literal(query_vector.vector, Vector(dimensions))
    )
    # With filters, keep scanning the index until enough rows pass them.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    rows = (
        await session.execute(
            base.add_columns(distance.label("distance"))
            .where(
                MemoryChunk.embedding_model == query_vector.model,
                MemoryChunk.embedding_dimensions == literal_column(str(int(dimensions))),
                MemoryChunk.embedding.is_not(None),
                MemoryItem.workspace_id.in_(query_vector.workspace_ids),
            )
            .order_by(distance, MemoryChunk.id)
            .limit(VECTOR_CANDIDATES)
        )
    ).all()
    rows = sorted(
        (row for row in rows if row.distance <= MAX_VECTOR_DISTANCE),
        key=lambda row: (row.distance, row.chunk_id),
    )
    return [_candidate(row) for row in rows]


async def _still_readable(
    session: AsyncSession,
    visibility: _Visibility,
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    within_ceiling: bool,
    chunk_ids: set[uuid.UUID],
) -> dict[uuid.UUID, _Candidate]:
    """The candidates read again, as they are now, keeping only what the caller still reads.

    The text candidates were read before the query was embedded: a level, the
    trash, a membership or the ceiling may have changed while the provider
    answered. Ranks, counts, facets and the cursor come only from what is left.
    """
    if not chunk_ids:
        return {}
    if within_ceiling:
        workspaces = list(
            await session.scalars(
                select(Workspace)
                .where(Workspace.id.in_([workspace.id for workspace in workspaces]))
                .execution_options(populate_existing=True)
            )
        )
        if not workspaces:
            return {}
    rows = await session.execute(
        _readable_chunks(
            visibility, _CANDIDATE_COLUMNS, workspaces, project_ids, filters, within_ceiling
        ).where(MemoryChunk.id.in_(list(chunk_ids)))
    )
    return {row.chunk_id: _candidate(row) for row in rows}


@dataclass(frozen=True, slots=True)
class _Scored:
    candidate: _Candidate
    score: float
    # The passage as the readers read it, when it is not the one stored.
    text: str | None = None


async def _as_read(
    session: AsyncSession,
    principals: Sequence[Principal],
    scored: list[_Scored],
    query: str,
    question: QuestionTerms | None,
) -> list[_Scored]:
    """``scored`` with the text its readers read (``memory.access.texts_for``). An item whose
    text is not the one stored is found by the words of its own, and once, with its passage
    that answers best: the vector of the whole text does not bring it. That passage is no
    chunk of those stored, and counts as the last of its item. Of a row whose text is
    the one stored, only its passages: a summary may tell what the row said before."""
    texts = await access.texts_for(session, principals, [entry.candidate for entry in scored])
    if not texts:
        return scored
    stored = {
        chunk_id: (passage, body, " ".join(labels or ()))
        for chunk_id, passage, body, labels in await session.execute(
            select(MemoryChunk.id, MemoryChunk.body, MemoryItem.body, MemoryItem.labels)
            .join(MemoryItem, MemoryItem.id == MemoryChunk.item_id)
            .where(
                MemoryChunk.id.in_(
                    [e.candidate.chunk_id for e in scored if e.candidate.item_id in texts]
                )
            )
        )
    }
    own = {
        entry.candidate.item_id: (entry.candidate.title or "", stored[entry.candidate.chunk_id][2])
        for entry in scored
        if texts.get(entry.candidate.item_id) is not None and entry.candidate.chunk_id in stored
    }
    found = await _best_passages(session, own, texts, query, question) if own else {}
    kept = []
    for entry in reversed(scored):
        item_id, chunk_id = entry.candidate.item_id, entry.candidate.chunk_id
        if item_id not in texts:
            kept.append(entry)
        elif texts[item_id] is None:
            passage, body, _ = stored.get(chunk_id, (None, "", ""))
            if passage in chunk_text(body):
                kept.append(entry)
        elif item_id in found:
            kept.append(dataclasses.replace(entry, text=found.pop(item_id)))
    return kept[::-1]


async def _without(session: AsyncSession, scored: list[_Scored], query: str) -> list[_Scored]:
    """``scored`` without the stored passages that hold a word the query leaves out."""
    left_out = [text_query(literal(word)) for word in excluded_words(query)]
    ids = [entry.candidate.chunk_id for entry in scored if entry.text is None]
    if not left_out or not ids:
        return scored
    matches = MemoryChunk.search_vector.op("@@", return_type=Boolean)
    dropped = set(
        await session.scalars(
            select(MemoryChunk.id).where(
                MemoryChunk.id.in_(ids), or_(*(matches(word) for word in left_out))
            )
        )
    )
    return [e for e in scored if e.text is not None or e.candidate.chunk_id not in dropped]


async def _best_passages(
    session: AsyncSession,
    own: dict[uuid.UUID, tuple[str, str]],
    texts: Mapping[uuid.UUID, str | None],
    query: str,
    question: QuestionTerms | None,
) -> dict[uuid.UUID, str]:
    """Of each of these items (its title and labels), the passage of its text in ``texts``
    that matches best."""
    pieces = values(
        column("item_id", Uuid),
        column("ordinal", Integer),
        column("title", String),
        column("labels", String),
        column("body", String),
        name="read_pieces",
    ).data(
        [
            (item_id, ordinal, title, labels, piece)
            for item_id, (title, labels) in own.items()
            for ordinal, piece in enumerate(chunk_text(texts[item_id] or ""))
        ]
        or [(uuid.uuid4(), 0, "", "", "")]
    )
    vector = document_vector(pieces.c.title, pieces.c.body, pieces.c.labels)
    matches = vector.op("@@", return_type=Boolean)
    stmt = select(pieces.c.item_id, pieces.c.body)
    if question is not None and question.terms:
        wanted = [q for q in await _term_queries(session, question.terms) if q]
        if not wanted:
            return {}
        asked = _tsquery(_any_of(wanted))
        if question.excluded:
            left_out = await _term_queries(session, [Term(word) for word in question.excluded])
            if any(left_out):
                stmt = stmt.where(~matches(_tsquery(_any_of([q for q in left_out if q]))))
    else:
        asked = select(text_query(literal(query))).scalar_subquery()
    rows = await session.execute(
        stmt.where(matches(asked)).order_by(func.ts_rank(vector, asked, 1).desc(), pieces.c.ordinal)
    )
    found: dict[uuid.UUID, str] = {}
    for item_id, body in rows:
        found.setdefault(item_id, body)
    return found


async def _ranked_chunks(
    session: AsyncSession,
    visibility: _Visibility,
    user_id: uuid.UUID | None,
    query: str,
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    within_ceiling: bool,
    match: Match,
    rewritten: Rewritten | None = None,
    *,
    lexical_only: bool = False,
) -> tuple[list[_Scored], Mode, Notice | None]:
    """Every candidate chunk with its fused score, best first."""
    base = _readable_chunks(
        visibility, _CANDIDATE_COLUMNS, workspaces, project_ids, filters, within_ceiling
    )
    asked = query
    if (kept := without_excluded(query)) != query and await people.outside(
        session, visibility.principals
    ):
        # What a word left out takes away would tell who is named: it counts only below.
        query = kept
    question = question_terms(query) if match == "any" else None
    if question is not None and question.terms:
        lists = [await _any_word_candidates(session, base, question)]
    else:
        lists = [await _text_candidates(session, base, query)]
    query_vectors, notice = (
        ([], None)
        if lexical_only
        else await _query_vectors(session, user_id, query, workspaces, rewritten)
    )
    for query_vector in query_vectors:
        lists.append(await _vector_candidates(session, base, query_vector))
    current = await _still_readable(
        session,
        visibility,
        workspaces,
        project_ids,
        filters,
        within_ceiling,
        {candidate.chunk_id for ranked in lists for candidate in ranked},
    )
    lists = [
        [current[candidate.chunk_id] for candidate in ranked if candidate.chunk_id in current]
        for ranked in lists
    ]
    scores: dict[uuid.UUID, float] = {}
    candidates: dict[uuid.UUID, _Candidate] = {}
    for ranked in lists:
        for rank, candidate in enumerate(ranked, start=1):
            scores[candidate.chunk_id] = scores.get(candidate.chunk_id, 0.0) + 1 / (RRF_K + rank)
            candidates[candidate.chunk_id] = candidate
    terms = _highlighted(query, match)
    scored = []
    for chunk_id, score in scores.items():
        candidate = candidates[chunk_id]
        if same_text(candidate.title, query):
            score += EXACT_TITLE_BOOST
        elif title_matches(candidate.title, terms):
            score += TITLE_BOOST
        scored.append(_Scored(candidate, score))
    scored.sort(key=lambda entry: (-entry.score, str(entry.candidate.chunk_id)))
    question = question_terms(asked) if match == "any" else None
    scored = await _as_read(session, visibility.principals, scored, asked, question)
    if asked != query:
        scored = await _without(session, scored, asked)
    return scored, "hybrid" if query_vectors else "text", notice


def _highlighted(query: str, match: Match) -> list[str]:
    """The words of the query that a title or a snippet is compared with."""
    words = question_terms(query).words if match == "any" else []
    return words or query_terms(query)


def _clean(query: str) -> str:
    return " ".join(query.split())[:MAX_QUERY_LENGTH]


# --- Cursor -----------------------------------------------------------------


def _filters_part(filters: SearchFilters) -> str:
    """The filters as cursors tie to them; an unset database filter leaves them as they were."""
    text = str(filters)
    if filters.database_id is None:
        text = text.removesuffix(", database_id=None)") + ")"
    return text


def _fingerprint(*parts: object) -> str:
    canonical = json.dumps(parts, default=str, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _encode_cursor(offset: int, fingerprint: str) -> str:
    return base64.urlsafe_b64encode(f"{fingerprint}:{offset}".encode()).decode()


def _decode_cursor(cursor: str, fingerprint: str) -> int:
    try:
        tied_to, offset = base64.urlsafe_b64decode(cursor.encode()).decode().split(":")
        position = int(offset)
    except ValueError:
        raise InvalidCursor() from None
    if tied_to != fingerprint or position < 0:
        raise InvalidCursor()
    return position


# --- Public API -------------------------------------------------------------


def _counted(values: Counter, labels: dict | None = None) -> list[Facet]:
    return [
        Facet(str(value), count, labels.get(value) if labels else None)
        for value, count in sorted(values.items(), key=lambda pair: (-pair[1], str(pair[0])))
    ]


async def search(
    session: AsyncSession,
    principal: Principal,
    query: str,
    *,
    workspace_ids: Sequence[uuid.UUID] | None = None,
    project_ids: Sequence[uuid.UUID] | None = None,
    filters: SearchFilters = SearchFilters(),
    limit: int = 20,
    cursor: str | None = None,
    match: Match = "all",
    lexical_only: bool = False,
    contradictions: bool = False,
) -> SearchResults:
    """Items matching ``query`` that the caller can read, best first, one hit per item.

    ``workspace_ids`` and ``project_ids`` narrow the search; without them it
    spans every workspace of the caller. A workspace or project the caller
    cannot reach simply yields nothing. ``match="any"`` treats the query as a
    question (see :func:`retrieve`); the search box keeps every word. With
    ``lexical_only`` the query is matched by its words alone and never sent to an
    embedding model: for a query made of stored content, whose level the model
    provider may not be allowed to see. With ``contradictions``, the newer fact of an open
    contradiction ranks where the older one did, over all pages, and each fact hit tells of
    the facts it contradicts that the caller can read (:attr:`SearchHit.disagreements`).
    Raises :class:`InvalidCursor`.
    """
    query = _clean(query)
    fingerprint = _fingerprint(
        query,
        sorted(map(str, workspace_ids)) if workspace_ids is not None else None,
        sorted(map(str, project_ids)) if project_ids is not None else None,
        _filters_part(filters),
        match,
        contradictions,
    )
    offset = _decode_cursor(cursor, fingerprint) if cursor else 0
    workspaces = await _workspaces(
        session, principal, workspace_ids, project_ids, filters.database_id, filters.connection_id
    )
    if not query or not workspaces:
        mode, notice = "text", None
        return SearchResults([], mode, notice, None, Facets())
    visibility = _visibility(principal)
    scored, mode, notice = await _ranked_chunks(
        session,
        visibility,
        principal.user_id,
        query,
        workspaces,
        project_ids,
        filters,
        within_ceiling=False,
        match=match,
        lexical_only=lexical_only,
    )
    best: dict[uuid.UUID, _Scored] = {}
    for entry in scored:
        best.setdefault(entry.candidate.item_id, entry)
    candidates = list(best.values())
    workspace_names = {workspace.id: workspace.name for workspace in workspaces}
    for _ in range(_READS):
        ranked = candidates
        found: dict[uuid.UUID, list[Disagreement]] = {}
        if contradictions:
            found = await disagreements(
                session,
                principal,
                [
                    entry.candidate.item_id
                    for entry in ranked
                    if entry.candidate.kind is MemoryKind.FACT
                ],
                max_level_rank=filters.max_level_rank,
            )
            ranked = _newer_first(ranked, found)
        # Read before the final check below, and only shown for what passes it.
        project_names = dict(
            (
                await session.execute(
                    select(Project.id, Project.name).where(
                        Project.id.in_({entry.candidate.project_id for entry in ranked})
                    )
                )
            ).all()
        )
        shown = await _surviving(
            session, visibility, workspaces, project_ids, filters, ranked, offset, limit
        )
        page = shown[offset : offset + limit]
        next_cursor = (
            _encode_cursor(offset + limit, fingerprint) if offset + limit < len(shown) else None
        )
        facets = Facets(
            kinds=_counted(Counter(row.kind.value for row in shown)),
            source_types=_counted(Counter(row.source_type for row in shown)),
            projects=_counted(Counter(row.project_id for row in shown), project_names),
            workspaces=_counted(Counter(row.workspace_id for row in shown), workspace_names),
        )
        terms = _highlighted(query, match)
        icons = await _content_icons(session, principal, page)
        hits = [
            _hit(
                row,
                author,
                ranked[row.position],
                terms,
                project_names,
                workspace_names,
                icons,
            )
            for row, author in zip(
                page, await people.authors(session, principal, page), strict=True
            )
        ]
        if not contradictions:
            break
        # The hits themselves and what is told of them are read again, in one statement.
        readable, final = await _read_final(
            session, principal, visibility, workspaces, project_ids, filters, hits
        )
        changed = {
            hit.item_id
            for hit in hits
            if hit.chunk_id not in readable or _pairs(found, hit) != _pairs(final, hit)
        }
        if not changed:
            break
        # Access or a decision changed while the page was read: the ranking, the hits and the
        # totals were read before it, so all are read again.
    else:
        # A page that never settles is refused: the totals and the cursor would count what
        # is left out of it.
        raise DatabaseBusy()
    if contradictions:
        page_ids = {row.item_id for row in page}
        shown_ids = {row.item_id for row in shown}
        # A tie broken by verification can still put an older fact first.
        hits = [
            dataclasses.replace(
                hit,
                disagreements=tuple(told(final.get(hit.item_id, ()), page_ids, shown_ids)),
            )
            for hit in newer_first(hits, lambda hit: hit.item_id, final)
        ]
    # The flags are read after the hits: only those of a hit the caller still reads.
    summaries = await derivations.shown(
        session,
        principal,
        [hit.item_id for hit in hits],
        max_level_rank=filters.max_level_rank,
        recheck=True,
    )
    hits = [_with_summary(hit, summaries.get(hit.item_id)) for hit in hits]
    scans = await access.read_from_scans(session, [hit.item_id for hit in hits])
    hits = [dataclasses.replace(hit, from_scan=hit.item_id in scans) for hit in hits]
    # The flags were read after the filters: a redo asked or done meanwhile moved a hit in
    # or out of what was asked for, and the totals and the cursor counted it as it was.
    if (filters.verified_only and any(not hit.verified for hit in hits)) or (
        filters.unverified_only and any(hit.verified for hit in hits)
    ):
        raise DatabaseBusy()
    return SearchResults(hits, mode, notice, next_cursor, facets)


def _with_summary(hit: SearchHit, summary: derivations.Shown | None) -> SearchHit:
    """A hit with what is known of it as a summary: flagged, it is no longer shown as
    verified, as Ask cites it."""
    if summary is None or not summary.flagged:
        return dataclasses.replace(hit, summary=summary)
    verification = hit.page_verification
    # Read as text from SQL: compared by value.
    if verification == VerificationState.VERIFIED:
        verification = VerificationState.UNVERIFIED
    return dataclasses.replace(hit, summary=summary, verified=False, page_verification=verification)


async def _read_final(
    session: AsyncSession,
    principal: Principal,
    visibility: _Visibility,
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    hits: list[SearchHit],
) -> tuple[set[uuid.UUID], dict[uuid.UUID, list[Disagreement]]]:
    """The chunks of ``hits`` the caller still reads, and what is told of their facts, read
    together in one statement: a hit that is no longer readable shows in neither."""
    if not hits:
        return set(), {}
    fact_ids = [hit.item_id for hit in hits if hit.kind is MemoryKind.FACT]
    pairs = disagreements_query(principal, fact_ids, max_level_rank=filters.max_level_rank)
    # A chunk takes the place of a pair: its id in the first column, nothing in the others,
    # while a pair always has a relation.
    empty = [cast(null(), column.type).label(column.name) for column in pairs.selected_columns][1:]
    chunks = _readable_chunks(
        visibility,
        (MemoryChunk.id.label("pair_id"), *empty),
        workspaces,
        project_ids,
        filters,
        False,
    ).where(MemoryChunk.id.in_([hit.chunk_id for hit in hits]))
    rows = (await session.execute(union_all(chunks, pairs))).all()
    readable = {row.pair_id for row in rows if row.relation is None}
    return readable, told_by_fact([row for row in rows if row.relation is not None], fact_ids)


def _pairs(found: dict[uuid.UUID, list[Disagreement]], hit: SearchHit) -> set:
    """What a hit is told to disagree with: the facts and how."""
    return {(entry.other_id, entry.relation) for entry in found.get(hit.item_id, ())}


def _newer_first(
    ranked: list[_Scored], found: dict[uuid.UUID, list[Disagreement]]
) -> list[_Scored]:
    """``ranked`` with the newer fact of each open contradiction in the place of the older
    one, which follows it. The scores keep their places, so the others keep their order."""
    if not found:
        return ranked
    scores = [entry.score for entry in ranked]
    ordered = newer_first(ranked, lambda entry: entry.candidate.item_id, found)
    return [
        dataclasses.replace(entry, score=score)
        for entry, score in zip(ordered, scores, strict=True)
    ]


async def _content_icons(
    session: AsyncSession, principal: Principal, rows: Sequence
) -> dict[tuple[Mirrored, uuid.UUID], str]:
    """Resolve icons only for live targets the caller can still read in the hit's project."""
    named = {(mirrored(row), row.project_id) for row in rows}
    scope = permissions.access_scope_cte(principal)
    queries = []
    for model, is_board in ((Page, False), (Whiteboard, True)):
        ids = {target.whiteboard_id if is_board else target.page_id for target, _ in named}
        ids.discard(None)
        if ids:
            queries.append(
                select(model.id, model.project_id, model.icon, literal(is_board))
                .join(
                    scope,
                    permissions.content_visible(
                        principal,
                        scope,
                        model.project_id,
                        model.level_rank,
                        audience_id=Page.audience_id if model is Page else None,
                    ),
                )
                .where(model.id.in_(ids), model.icon.is_not(None), model.trashed_at.is_(None))
            )
    if not queries:
        return {}
    found = await session.execute(union_all(*queries))
    icons = {}
    for target_id, project_id, icon, is_board in found:
        target = Mirrored(whiteboard_id=target_id) if is_board else Mirrored(page_id=target_id)
        if (target, project_id) in named:
            icons[target, project_id] = icon
    return icons


_HIT_COLUMNS = (
    MemoryChunk.id.label("chunk_id"),
    MemoryItem.id.label("item_id"),
    MemoryItem.kind,
    MemoryItem.workspace_id,
    MemoryItem.project_id,
    MemoryItem.title,
    MemoryItem.url,
    MemoryItem.external_id,
    MemoryItem.source_type,
    MemoryItem.item_type,
    MemoryItem.level_rank,
    MemoryItem.audience_id,
    MemoryItem.author_name,
    MemoryItem.author_user_id,
    MemoryItem.author_external_id,
    MemoryItem.occurred_at,
    MemoryItem.origin,
    MemoryItem.verified,
)


async def _surviving(
    session: AsyncSession,
    visibility: _Visibility,
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    ranked: list[_Scored],
    offset: int,
    limit: int,
) -> list:
    """The ranked chunks the caller still reads, in rank order, read in one statement.

    The last read of a search: hits, totals, labels, facets and the cursor all
    come from these rows, so a change committed during the earlier queries is
    reflected in every part of the response alike. Only the rows of the
    requested page carry their text, for the snippet.
    """
    if not ranked:
        return []
    positions = values(
        column("chunk_id", Uuid),
        column("position", Integer),
        column("score", Float),
        name="ranked_chunks",
    ).data(
        [(entry.candidate.chunk_id, position, entry.score) for position, entry in enumerate(ranked)]
    )
    verification = _page_verification(visibility)
    order = (
        positions.c.score.desc(),
        (verification == VerificationState.VERIFIED).is_(True).desc(),
        positions.c.position,
    )
    place = func.row_number().over(order_by=order)
    body = case((place.between(offset + 1, offset + limit), MemoryChunk.body)).label("body")
    columns = (*_HIT_COLUMNS, positions.c.position, verification.label("page_verification"), body)
    stmt = (
        _readable_chunks(visibility, columns, workspaces, project_ids, filters, False)
        .join(positions, positions.c.chunk_id == MemoryChunk.id)
        .order_by(*order)
    )
    return list((await session.execute(stmt)).all())


def _hit(
    row,
    author_name: str | None,
    entry: _Scored,
    terms: list[str],
    project_names: dict[uuid.UUID, str],
    workspace_names: dict[uuid.UUID, str],
    icons: dict[tuple[Mirrored, uuid.UUID], str],
) -> SearchHit:
    target = mirrored(row)
    return SearchHit(
        item_id=row.item_id,
        chunk_id=row.chunk_id,
        kind=row.kind,
        workspace_id=row.workspace_id,
        workspace_name=workspace_names.get(row.workspace_id, ""),
        project_id=row.project_id,
        project_name=project_names.get(row.project_id, ""),
        title=row.title,
        url=row.url,
        page_id=target.page_id,
        whiteboard_id=target.whiteboard_id,
        source_type=row.source_type,
        item_type=row.item_type,
        level_rank=row.level_rank,
        private=row.audience_id is not None,
        author_name=author_name,
        occurred_at=row.occurred_at,
        origin=row.origin,
        verified=row.verified,
        snippet=snippet(row.body if entry.text is None else entry.text, terms),
        score=entry.score,
        icon=icons.get((target, row.project_id)),
        audience_id=row.audience_id,
        page_verification=row.page_verification,
    )


async def retrieve(
    session: AsyncSession,
    principal: Principal,
    query: str,
    *,
    workspace_ids: Sequence[uuid.UUID] | None = None,
    project_ids: Sequence[uuid.UUID] | None = None,
    filters: SearchFilters = SearchFilters(),
    k: int = 8,
    within_ceiling: bool = True,
    match: Match = "any",
    rewritten: Rewritten | None = None,
    rank_verified: bool = False,
    lexical_only: bool = False,
    told_to: Sequence[Principal] = (),
) -> list[RetrievedChunk]:
    """The ``k`` passages that best match ``query`` among what the caller can read.

    For grounding an answer: each passage carries its text and what a citation
    needs. ``within_ceiling`` (the default) keeps only content each workspace
    allows to send to an external model provider; pass False only when the
    passages will not be sent to one.

    ``query`` is a question: by default (``match="any"``) a chunk matches by
    words when it contains any meaningful word of it (stop words, question words
    and punctuation are dropped; codes, numbers and quoted phrases are kept),
    ranked by how much of the question it covers, rare words weighing more,
    and by how close together they are. Chunks matching only common words are
    dropped. The vectors, when there are any, are fused with this ranking.

    Pass ``rewritten`` when a model wrote ``query`` from earlier answers (see
    :class:`Rewritten`). With ``lexical_only`` the search skips query embedding.
    ``told_to`` are others who will read what is written from the passages: each passage has
    the text they and the caller read together.
    """
    query = _clean(query)
    workspaces = await _workspaces(
        session, principal, workspace_ids, project_ids, filters.database_id, filters.connection_id
    )
    if not query or not workspaces:
        return []
    return await _passages(
        session,
        dataclasses.replace(_visibility(principal), principals=(principal, *told_to)),
        principal.user_id,
        query,
        workspaces,
        project_ids,
        filters,
        k=k,
        within_ceiling=within_ceiling,
        match=match,
        rewritten=rewritten,
        rank_verified=rank_verified,
        lexical_only=lexical_only,
    )


@dataclass(frozen=True, slots=True)
class Readable:
    """An item as a caller can read it at this moment: where it is, its level, the private
    audience it is restricted to and whether its project is private."""

    workspace_id: uuid.UUID
    level_rank: int
    project_id: uuid.UUID | None = None
    audience_id: uuid.UUID | None = None
    project_private: bool = False


async def _readable_now(
    session: AsyncSession,
    visibility: _Visibility,
    item_ids: Collection[uuid.UUID],
    workspace_ids: Sequence[uuid.UUID] | None,
    project_ids: Sequence[uuid.UUID] | None,
) -> dict[uuid.UUID, Readable]:
    if not item_ids:
        return {}
    # Columns, not entities: an item loaded earlier in the session would keep its old level.
    private = MemoryItem.project_id.in_(
        select(Project.id).where(Project.visibility == ProjectVisibility.PRIVATE).correlate(None)
    )
    stmt = (
        select(
            MemoryItem.id,
            MemoryItem.workspace_id,
            MemoryItem.level_rank,
            MemoryItem.project_id,
            MemoryItem.audience_id,
            private.label("project_private"),
        )
        .join(visibility.scope, visibility.condition)
        .where(MemoryItem.id.in_(list(item_ids)))
    )
    if workspace_ids is not None:
        stmt = stmt.where(MemoryItem.workspace_id.in_(list(workspace_ids)))
    if project_ids is not None:
        stmt = stmt.where(MemoryItem.project_id.in_(list(project_ids)))
    rows = await session.execute(stmt)
    return {
        row.id: Readable(
            row.workspace_id, row.level_rank, row.project_id, row.audience_id, row.project_private
        )
        for row in rows
    }


async def readable_now(
    session: AsyncSession,
    principal: Principal,
    item_ids: Collection[uuid.UUID],
    *,
    workspace_ids: Sequence[uuid.UUID] | None = None,
    project_ids: Sequence[uuid.UUID] | None = None,
) -> dict[uuid.UUID, Readable]:
    """The items among ``item_ids`` the caller still reads, as they are now.

    For what was retrieved a while ago and is about to be used (a prompt):
    project, level, audience, trash and review status are read again, within
    the same limits as :func:`retrieve`.
    """
    return await _readable_now(
        session, _visibility(principal), item_ids, workspace_ids, project_ids
    )


async def readable_now_shared(
    session: AsyncSession,
    principals: Sequence[Principal],
    item_ids: Collection[uuid.UUID],
    *,
    workspace_id: uuid.UUID,
    audience_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, Readable]:
    """:func:`readable_now` for what every one of ``principals`` reads (:func:`retrieve_shared`)."""
    if not principals:
        return {}
    visibility = await _shared_visibility(session, principals, workspace_id, audience_id)
    if visibility is None:
        return {}
    return await _readable_now(session, visibility, item_ids, [workspace_id], None)


async def _passages(
    session: AsyncSession,
    visibility: _Visibility,
    user_id: uuid.UUID | None,
    query: str,
    workspaces: list[Workspace],
    project_ids: Sequence[uuid.UUID] | None,
    filters: SearchFilters,
    *,
    k: int,
    within_ceiling: bool,
    match: Match,
    rewritten: Rewritten | None = None,
    rank_verified: bool = False,
    lexical_only: bool = False,
) -> list[RetrievedChunk]:
    scored, _, _ = await _ranked_chunks(
        session,
        visibility,
        user_id,
        query,
        workspaces,
        project_ids,
        filters,
        within_ceiling,
        match,
        rewritten,
        lexical_only=lexical_only,
    )
    if not scored:
        return []
    if rank_verified:
        floor = max(ANSWER_MIN_SCORE, scored[0].score * ANSWER_RELATIVE_FLOOR)
        scored = [entry for entry in scored if entry.score >= floor]
    else:
        scored = scored[:k]
    if not scored:
        return []
    positions = values(
        column("chunk_id", Uuid), column("position", Integer), name="ranked_passages"
    ).data([(entry.candidate.chunk_id, position) for position, entry in enumerate(scored)])
    verification = _page_verification(visibility)
    inputs = (
        select(derived.item_inputs.c.input_id)
        .where(derived.item_inputs.c.item_id == MemoryItem.id)
        .correlate(MemoryItem)
    )
    stmt = _readable_chunks(
        visibility,
        [
            MemoryItem,
            MemoryChunk.body,
            positions.c.position,
            verification,
            func.array(inputs.scalar_subquery()),
        ],
        workspaces,
        project_ids,
        filters,
        within_ceiling,
    ).join(positions, positions.c.chunk_id == MemoryChunk.id)
    order: dict[int, int] = {}
    if rank_verified:
        # A summary flagged as needing a redo or older than a source of it is not trusted
        # as verified. A source it was written from that is retrieved too comes right before
        # it; everything else keeps its place by relevance.
        flagged = derivations.flagged()
        verified = and_(
            or_(
                verification == VerificationState.VERIFIED,
                and_(MemoryItem.kind == MemoryKind.FACT, MemoryItem.verified.is_(True)),
            ),
            ~flagged,
        )
        ranked = _readable_chunks(
            visibility,
            [positions.c.position, MemoryItem.id, verified, flagged],
            workspaces,
            project_ids,
            filters,
            within_ceiling,
        ).join(positions, positions.c.chunk_id == MemoryChunk.id)
        chosen = await _sources_first(session, (await session.execute(ranked)).all(), k)
        order = {position: index for index, position in enumerate(chosen)}
        stmt = stmt.where(positions.c.position.in_(chosen))
    rows = (await session.execute(stmt.order_by(positions.c.position).limit(k))).all()
    if order:
        rows.sort(key=lambda row: order[row.position])
    passages = []
    for item, body, position, state, input_ids in rows:
        entry = scored[position]
        passages.append(
            RetrievedChunk(
                chunk_id=entry.candidate.chunk_id if entry.text is None else None,
                item_id=item.id,
                workspace_id=item.workspace_id,
                project_id=item.project_id,
                kind=item.kind,
                title=item.title,
                text=body if entry.text is None else entry.text,
                url=item.url,
                page_id=mirrored(item).page_id,
                whiteboard_id=mirrored(item).whiteboard_id,
                source_type=item.source_type,
                item_type=item.item_type,
                level_rank=item.level_rank,
                origin=item.origin,
                verified=item.verified,
                occurred_at=item.occurred_at,
                score=entry.score,
                input_ids=tuple(input_ids),
                page_verification=VerificationState(state) if state else None,
            )
        )
    return passages


async def _sources_first(session: AsyncSession, ranked: Sequence[Any], k: int) -> list[int]:
    """The positions of the ``k`` passages to keep, in their order: trusted ones first, then
    by relevance, except that a source a flagged summary was written from comes right before
    the summary. ``ranked`` holds (position, item id, trusted, flagged) of each passage."""
    first: dict[uuid.UUID, int] = {}
    for position, item_id, _, _ in ranked:
        first[item_id] = min(position, first.get(item_id, position))
    summaries = {item_id for _, item_id, _, is_flagged in ranked if is_flagged}
    ahead: dict[uuid.UUID, int] = {}
    for summary_id, source_ids in (
        await derivations.sources_among(session, summaries, first)
    ).items():
        for source_id in source_ids:
            ahead[source_id] = min(first[summary_id], ahead.get(source_id, first[summary_id]))

    def key(row: Any) -> tuple[bool, int, bool, int]:
        position, item_id, trusted, _ = row
        slot = min(position, ahead.get(item_id, position))
        return (trusted is not True, slot, slot == position, position)

    return [row[0] for row in sorted(ranked, key=key)[:k]]


# --- Several readers ---------------------------------------------------------

_ROLES = (Role.VIEWER, Role.EDITOR, Role.ADMIN, Role.OWNER)


async def _shared_visibility(
    session: AsyncSession,
    principals: Sequence[Principal],
    workspace_id: uuid.UUID,
    audience_id: uuid.UUID | None,
) -> _Visibility | None:
    """What every principal can read in a workspace, as one scope and one condition.

    The access scopes of all principals are read in one query and reduced here:
    the projects all of them reach, each with the lowest clearance (token caps
    included) and the lowest role among them. None when they share nothing.
    """
    scopes = union_all(
        *(
            permissions.access_scope(principal, workspace_id=workspace_id).add_columns(
                literal(index).label("reader")
            )
            for index, principal in enumerate(principals)
        )
    ).subquery()
    readers: dict[uuid.UUID, set[int]] = {}
    clearance: dict[uuid.UUID, int] = {}
    role: dict[uuid.UUID, Role] = {}
    for row in await session.execute(select(scopes)):
        project = row.project_id
        readers.setdefault(project, set()).add(row.reader)
        clearance[project] = min(clearance.get(project, row.clearance_rank), row.clearance_rank)
        role[project] = min(role.get(project, row.role), row.role, key=_ROLES.index)
    common = [project for project, who in readers.items() if len(who) == len(principals)]
    if not common:
        return None
    shared = values(
        column("workspace_id", Uuid),
        column("project_id", Uuid),
        column("role", String),
        column("clearance_rank", Integer),
        name="shared_scope_rows",
    ).data([(workspace_id, project, role[project].value, clearance[project]) for project in common])
    scope = select(shared).cte("shared_scope")
    item = MemoryItem
    predicates = [
        item.project_id == scope.c.project_id,
        item.level_rank <= scope.c.clearance_rank,
        access.shown(),
        derived.active_item(item.id),
        # Content of a private audience only when it is the given one ...
        item.audience_id.is_(None)
        if audience_id is None
        else or_(item.audience_id.is_(None), item.audience_id == audience_id),
    ]
    for principal in principals:
        # ... and every reader is part of it (and, through a token, may read conversations).
        predicates.append(permissions.audience_visible(principal, item.audience_id))
        predicates.append(access.within_conversations_option(principal, item))
        target = permissions.ContentTarget(
            principal, scope, item.project_id, item.level_rank, item.audience_id
        )
        for policy in registry.scope_policies:
            predicate = policy(target)
            if predicate is not None:
                predicates.append(predicate)
    return _Visibility(scope, and_(*predicates), tuple(principals))


async def retrieve_shared(
    session: AsyncSession,
    principals: Sequence[Principal],
    query: str,
    *,
    workspace_id: uuid.UUID,
    audience_id: uuid.UUID | None = None,
    k: int = 8,
    within_ceiling: bool = True,
    match: Match = "any",
    rewritten: Rewritten | None = None,
    rank_verified: bool = False,
    lexical_only: bool = False,
) -> list[RetrievedChunk]:
    """Passages that every one of ``principals`` can read, for an answer they all see.

    For a conversation: pass its readers and, for a private channel or a direct
    conversation, its ``audience_id``. Content restricted to another audience
    never qualifies; content of ``audience_id`` only when every reader is in it.
    No principals, nothing in common: no passages.
    """
    query = _clean(query)
    if not principals or not query:
        return []
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        return []
    visibility = await _shared_visibility(session, principals, workspace_id, audience_id)
    if visibility is None:
        return []
    return await _passages(
        session,
        visibility,
        None,
        query,
        [workspace],
        None,
        SearchFilters(),
        k=k,
        within_ceiling=within_ceiling,
        match=match,
        rewritten=rewritten,
        rank_verified=rank_verified,
        lexical_only=lexical_only,
    )


# --- While typing -------------------------------------------------------------

MAX_SUGGESTIONS = 20


@dataclass(frozen=True, slots=True)
class Suggestion:
    """An item whose title starts with, or has words starting with, what was typed."""

    item_id: uuid.UUID
    kind: MemoryKind
    title: str
    workspace_id: uuid.UUID
    workspace_name: str
    project_id: uuid.UUID
    project_name: str
    page_id: uuid.UUID | None
    whiteboard_id: uuid.UUID | None
    url: str | None
    source_type: str
    item_type: str
    level_rank: int
    private: bool
    origin: FactOrigin | None
    verified: bool
    # The emoji of the page the item mirrors.
    icon: str | None = None
    page_verification: VerificationState | None = None


async def suggest(
    session: AsyncSession,
    principal: Principal,
    text: str,
    *,
    workspace_ids: Sequence[uuid.UUID] | None = None,
    project_ids: Sequence[uuid.UUID] | None = None,
    kinds: Sequence[MemoryKind] | None = None,
    limit: int = 8,
) -> list[Suggestion]:
    """Readable items whose title matches what is being typed, word by word as prefixes.

    For pickers and the command palette: titles starting with the text come
    first, then shorter titles, then recent ones. Items without a title are
    not suggested. No model call, no snippet, no count. Each names its workspace
    and project: the caller reads the item, so reaches both.
    """
    prefixes = prefix_query(text[:MAX_QUERY_LENGTH])
    workspaces = await _workspaces(session, principal, workspace_ids, project_ids)
    if prefixes is None or not workspaces:
        return []
    filters = SearchFilters(kinds=tuple(kinds or ()))
    tsquery = select(_tsquery(prefixes))
    title = func.lower(func.unaccent(MemoryItem.title))
    visibility = _visibility(principal)
    verification = _page_verification(visibility)
    rows = await session.execute(
        _readable_chunks(
            visibility, [MemoryItem, verification], workspaces, project_ids, filters, False
        )
        .where(
            MemoryChunk.ordinal == 0,
            MemoryItem.title.is_not(None),
            MemoryChunk.search_vector.op("@@")(tsquery.scalar_subquery()),
        )
        .order_by(
            func.starts_with(title, fold(" ".join(text.split()))).desc(),
            func.length(MemoryItem.title),
            (verification == VerificationState.VERIFIED).is_(True).desc(),
            MemoryItem.occurred_at.desc(),
            MemoryItem.id,
        )
        .limit(min(limit, MAX_SUGGESTIONS))
    )
    items = list(rows)
    icons = await _content_icons(session, principal, [item for item, _ in items])
    workspace_names = {workspace.id: workspace.name for workspace in workspaces}
    project_names = dict(
        (
            await session.execute(
                select(Project.id, Project.name).where(
                    Project.id.in_({item.project_id for item, _ in items})
                )
            )
        ).all()
    )
    return [
        Suggestion(
            item_id=item.id,
            kind=item.kind,
            title=item.title,
            workspace_id=item.workspace_id,
            workspace_name=workspace_names[item.workspace_id],
            project_id=item.project_id,
            project_name=project_names[item.project_id],
            page_id=mirrored(item).page_id,
            whiteboard_id=mirrored(item).whiteboard_id,
            url=item.url,
            source_type=item.source_type,
            item_type=item.item_type,
            level_rank=item.level_rank,
            private=item.audience_id is not None,
            origin=item.origin,
            verified=item.verified,
            icon=icons.get((mirrored(item), item.project_id)),
            page_verification=state,
        )
        for item, state in items
    ]
