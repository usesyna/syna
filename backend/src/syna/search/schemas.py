import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from syna.memory.models import FactOrigin, MemoryKind
from syna.memory.schemas import SummarySignals
from syna.pages.models import VerificationState
from syna.search import service
from syna.search.service import MAX_QUERY_LENGTH, Mode, Notice, SearchFilters

Query = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_LENGTH)
]


class SearchParams(BaseModel):
    q: Query = Field(description="What to look for. Quotes, -word and or work as on the web.")
    project_id: list[uuid.UUID] | None = Field(default=None, description="Only these projects.")
    kind: list[MemoryKind] = Field(default_factory=list, description="Only these kinds.")
    source_type: list[str] = Field(
        default_factory=list, description="Only these sources (github, jira, manual, page...)."
    )
    connection_id: uuid.UUID | None = None
    author: str | None = Field(default=None, description="Author name in the source, any case.")
    author_user_id: uuid.UUID | None = None
    since: AwareDatetime | None = Field(default=None, description="Happened at or after.")
    until: AwareDatetime | None = Field(default=None, description="Happened before.")
    verified: bool = Field(default=False, description="Only facts confirmed by a person.")
    cursor: str | None = None
    limit: int = Field(default=20, ge=1, le=50)

    def filters(self) -> SearchFilters:
        return SearchFilters(
            kinds=tuple(self.kind),
            source_types=tuple(self.source_type),
            connection_id=self.connection_id,
            author_user_id=self.author_user_id,
            author=self.author,
            since=self.since,
            until=self.until,
            verified_only=self.verified,
        )


class AllWorkspacesSearchParams(SearchParams):
    workspace_id: list[uuid.UUID] | None = Field(
        default=None, description="Only these workspaces; by default every workspace of the caller."
    )


class SnippetPartOut(BaseModel):
    """Plain text: render it as text, emphasising the parts that match."""

    text: str
    match: bool


class SearchHitContradiction(BaseModel):
    """An open contradiction of a fact hit: the other fact, which the caller can read."""

    item_id: uuid.UUID
    title: str | None
    relation: Literal["contradict", "update"] = Field(
        description="contradict: both cannot be true; update: one is a newer version of the other."
    )
    newer: bool | None = Field(
        description="The other fact is dated later and ranks before this hit: it may hold. "
        "Null when it is not certain which of the two is later."
    )


class SearchHitOut(SummarySignals):
    item_id: uuid.UUID
    chunk_id: uuid.UUID
    kind: MemoryKind
    workspace_id: uuid.UUID
    workspace_name: str
    project_id: uuid.UUID
    project_name: str
    title: str | None
    url: str | None = Field(description="Link to the item in its source.")
    page_id: uuid.UUID | None = Field(description="Set when the item mirrors a page: open it.")
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the item mirrors a whiteboard: open it. `page_id` is then null."
    )
    source_type: str
    item_type: str
    level_rank: int
    private: bool = Field(description="Only members of its private audience can read it.")
    author_name: str | None
    occurred_at: datetime
    origin: FactOrigin | None = Field(description="Facts only: auto-extracted or written by hand.")
    verified: bool
    page_verification: VerificationState | None = None
    snippet: list[SnippetPartOut] = Field(description="The best matching passage.")
    score: float

    icon: str | None = Field(
        default=None,
        description="The emoji of the page or whiteboard the item mirrors, when it has one.",
    )
    from_scan: bool = Field(
        default=False,
        description="The text was read from a scan or a photo: letters and digits may be wrong.",
    )
    contradictions: list[SearchHitContradiction] = Field(
        default_factory=list,
        description="Facts only: open contradictions with a fact the caller can read. "
        "Of two, the newer ranks first.",
    )

    @classmethod
    def of(cls, hit: service.SearchHit) -> Self:
        fields = {
            name: getattr(hit, name)
            for name in cls.model_fields
            if name not in ("snippet", "contradictions", *SummarySignals.model_fields)
        }
        snippet = [SnippetPartOut(text=part.text, match=part.match) for part in hit.snippet]
        contradictions = [
            SearchHitContradiction(
                item_id=entry.other_id,
                title=entry.other_title,
                relation=entry.relation.value,
                newer=entry.other_is_newer,
            )
            for entry in hit.disagreements
        ]
        return cls(
            **fields,
            **SummarySignals.fields(hit.summary),
            snippet=snippet,
            contradictions=contradictions,
        )


class FacetOut(BaseModel):
    value: str
    count: int
    label: str | None = Field(description="Name of the project or workspace.")


class SearchFacetsOut(BaseModel):
    """Results per kind, source, project and workspace, over all pages."""

    kinds: list[FacetOut]
    source_types: list[FacetOut]
    projects: list[FacetOut]
    workspaces: list[FacetOut]


class SearchPage(BaseModel):
    hits: list[SearchHitOut]
    mode: Mode = Field(
        description="hybrid: words and meaning; text: words only (no embedding model available)."
    )
    notice: Notice | None = Field(
        description="Why the search used words only: no_model or provider_error."
    )
    next_cursor: str | None
    facets: SearchFacetsOut

    @classmethod
    def of(cls, results: service.SearchResults) -> Self:
        def facets(values: list[service.Facet]) -> list[FacetOut]:
            return [FacetOut(value=f.value, count=f.count, label=f.label) for f in values]

        return cls(
            hits=[SearchHitOut.of(hit) for hit in results.hits],
            mode=results.mode,
            notice=results.notice,
            next_cursor=results.next_cursor,
            facets=SearchFacetsOut(
                kinds=facets(results.facets.kinds),
                source_types=facets(results.facets.source_types),
                projects=facets(results.facets.projects),
                workspaces=facets(results.facets.workspaces),
            ),
        )


class SearchIndexStatus(BaseModel):
    """Indexing of what the caller can read in a workspace."""

    semantic: Literal["available", "not_configured"] = Field(
        description="Whether an embedding model is configured for the workspace."
    )
    model: str | None
    embedded: int
    pending: int
    failed: int
    above_ceiling: int = Field(description="Above the external processing ceiling: words only.")
    not_configured: int
    last_error: str | None = Field(description="Last provider error, for an administrator.")


class SuggestParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] = (
        Field(description="What has been typed so far; every word is a prefix.")
    )
    workspace_id: list[uuid.UUID] | None = Field(default=None, description="Only these workspaces.")
    project_id: list[uuid.UUID] | None = Field(default=None, description="Only these projects.")
    kind: list[MemoryKind] = Field(default_factory=list, description="Only these kinds.")
    limit: int = Field(default=8, ge=1, le=service.MAX_SUGGESTIONS)


class SuggestionOut(BaseModel):
    item_id: uuid.UUID
    kind: MemoryKind
    title: str
    workspace_id: uuid.UUID
    workspace_name: str
    project_id: uuid.UUID
    project_name: str
    page_id: uuid.UUID | None = Field(description="Set when the item mirrors a page: open it.")
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the item mirrors a whiteboard: open it. `page_id` is then null."
    )
    url: str | None
    source_type: str
    item_type: str
    level_rank: int
    private: bool
    origin: FactOrigin | None
    verified: bool
    page_verification: VerificationState | None = None

    icon: str | None = Field(
        default=None,
        description="The emoji of the page or whiteboard the item mirrors, when it has one.",
    )

    @classmethod
    def of(cls, suggestion: service.Suggestion) -> Self:
        return cls(**{name: getattr(suggestion, name) for name in cls.model_fields})


class Suggestions(BaseModel):
    items: list[SuggestionOut]


class ReindexRequest(BaseModel):
    embeddings: bool = Field(
        default=False, description="Also compute every embedding again (costs model usage)."
    )
