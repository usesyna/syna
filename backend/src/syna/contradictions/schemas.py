"""What the API says of facts and other sources that disagree."""

import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints

from syna.contradictions.models import Relation, Resolution, Status
from syna.contradictions.service import MAX_CONTEXT, Pair
from syna.memory.access import EvidenceReference
from syna.memory.content import excerpt
from syna.memory.dating import Dates
from syna.memory.models import MemoryKind, mirrored
from syna.memory.schemas import Body, MemoryItemOut, RelatedItem

Context = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_CONTEXT)]


class ContradictionFact(BaseModel):
    item: MemoryItemOut
    body: str = Field(description="The text of a fact; the beginning of any other source.")
    evidence: list[RelatedItem] = Field(description="With an excerpt of each item.")
    dated_at: datetime | None = Field(
        description="When it was written or last changed at its source. Null when not known."
    )
    revision: str = Field(description="What a decision is bound to: send it back to resolve.")
    passage: str | None = Field(
        description="What a source that an answer found to disagree says about it, word for word. "
        "Null for facts, and once the source no longer says it."
    )
    page_id: uuid.UUID | None = Field(description="Set when it is a page: open it.")
    whiteboard_id: uuid.UUID | None = Field(description="Set when it is a whiteboard: open it.")


class ContradictionOut(BaseModel):
    """Two facts, or other sources, that disagree, both readable by the caller."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    relation: Relation
    reason: str | None = Field(description="What differs, in the model's words.")
    status: Status
    level_rank: int = Field(description="The highest level of the two facts.")
    facts: list[ContradictionFact] = Field(
        description="In the order they came to Syna: `dated_at` says which one is later."
    )
    created_at: datetime
    resolution: Resolution | None
    winner_id: uuid.UUID | None
    effective_on: date | None
    first_context: str | None
    second_context: str | None
    merged_id: uuid.UUID | None
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    can_resolve: bool = Field(description="The caller edits the project of both.")
    resolutions: list[Resolution] = Field(
        description="What can be decided: only facts of one project can be kept or merged."
    )
    reopened: bool = Field(
        description="It was decided, then one of the two changed: the decision no longer counts "
        "and is to be taken again. `status` is then `open`."
    )
    current: bool = Field(
        description="Both facts still read as they were compared. When false, a decision "
        "was taken on earlier wording: ``facts`` shows the text as it reads now."
    )

    @classmethod
    def of(
        cls,
        pair: Pair,
        evidence: dict[uuid.UUID, list[EvidenceReference]],
        dates: Mapping[uuid.UUID, Dates],
        authors: Mapping[uuid.UUID, str | None],
    ) -> Self:
        """``authors``: of the facts, as the caller may read them."""
        row = pair.contradiction
        facts = sorted((pair.first, pair.second), key=lambda item: (item.created_at, item.id))
        contexts = {pair.first.id: row.first_context, pair.second.id: row.second_context}
        return cls(
            id=row.id,
            workspace_id=pair.first.workspace_id,
            project_id=pair.first.project_id,
            relation=row.relation,
            reason=row.reason if pair.compared else None,
            status=Status.OPEN if pair.is_open else Status.RESOLVED,
            level_rank=max(pair.first.level_rank, pair.second.level_rank),
            facts=[
                ContradictionFact(
                    item=MemoryItemOut.of(fact, author_name=authors[fact.id]),
                    body=fact.body if fact.kind is MemoryKind.FACT else excerpt(fact.body),
                    evidence=[RelatedItem.of_evidence(ref) for ref in evidence.get(fact.id, [])],
                    dated_at=dates[fact.id].latest if fact.id in dates else None,
                    revision=pair.revisions[fact.id],
                    passage=pair.passage(fact),
                    page_id=mirrored(fact).page_id,
                    whiteboard_id=mirrored(fact).whiteboard_id,
                )
                for fact in facts
            ],
            created_at=row.created_at,
            resolution=row.resolution,
            winner_id=row.winner_id,
            effective_on=row.effective_on,
            first_context=contexts[facts[0].id],
            second_context=contexts[facts[1].id],
            merged_id=row.merged_id,
            decided_by_id=row.decided_by_id,
            decided_at=row.decided_at,
            can_resolve=pair.can_resolve,
            resolutions=list(pair.resolutions),
            reopened=pair.reopened,
            current=pair.current,
        )


class ContradictionPage(BaseModel):
    items: list[ContradictionOut]
    next_cursor: str | None


class ContradictionCount(BaseModel):
    count: int = Field(description="Open contradictions the caller can resolve.")


class ContradictionResolve(BaseModel):
    """A reviewer's decision. Contexts and revisions follow the order of ``facts``."""

    resolution: Resolution
    revisions: list[str] = Field(
        min_length=2,
        max_length=2,
        description="The `revision` of each of the two as read: a change since gives 409.",
    )
    winner_id: uuid.UUID | None = Field(default=None, description="Keep and supersede.")
    effective_on: date | None = Field(default=None, description="Supersede.")
    first_context: Context | None = Field(default=None, description="Both: required.")
    second_context: Context | None = Field(default=None, description="Both: required.")
    no_conflict: bool = Field(
        default=False,
        description="Both: they do not contradict each other, and no context is needed.",
    )
    merged_text: Body | None = Field(default=None, description="Merge.")
