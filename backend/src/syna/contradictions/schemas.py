"""What the API says of contradicting facts."""

import uuid
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints

from syna.contradictions.models import Relation, Resolution, Status
from syna.contradictions.service import MAX_CONTEXT, Pair
from syna.memory.access import EvidenceReference
from syna.memory.schemas import Body, MemoryItemOut, RelatedItem

Context = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_CONTEXT)]


class ContradictionFact(BaseModel):
    item: MemoryItemOut
    body: str
    evidence: list[RelatedItem] = Field(description="With an excerpt of each item.")


class ContradictionOut(BaseModel):
    """Two facts that disagree, both readable by the caller."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    relation: Relation
    reason: str | None = Field(description="What differs, in the model's words.")
    status: Status
    level_rank: int = Field(description="The highest level of the two facts.")
    facts: list[ContradictionFact] = Field(description="The older fact first.")
    created_at: datetime
    resolution: Resolution | None
    winner_id: uuid.UUID | None
    effective_on: date | None
    first_context: str | None
    second_context: str | None
    merged_id: uuid.UUID | None
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    can_resolve: bool = Field(description="The caller edits the project of the facts.")
    current: bool = Field(
        description="Both facts still read as they were compared. When false, a decision "
        "was taken on earlier wording: ``facts`` shows the text as it reads now."
    )

    @classmethod
    def of(cls, pair: Pair, evidence: dict[uuid.UUID, list[EvidenceReference]]) -> Self:
        row = pair.contradiction
        facts = sorted((pair.first, pair.second), key=lambda item: (item.created_at, item.id))
        contexts = {pair.first.id: row.first_context, pair.second.id: row.second_context}
        return cls(
            id=row.id,
            workspace_id=pair.first.workspace_id,
            project_id=pair.first.project_id,
            relation=row.relation,
            reason=row.reason,
            status=row.status,
            level_rank=max(pair.first.level_rank, pair.second.level_rank),
            facts=[
                ContradictionFact(
                    item=MemoryItemOut.of(fact),
                    body=fact.body,
                    evidence=[RelatedItem.of_evidence(ref) for ref in evidence.get(fact.id, [])],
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
            current=pair.current,
        )


class ContradictionPage(BaseModel):
    items: list[ContradictionOut]
    next_cursor: str | None


class ContradictionCount(BaseModel):
    count: int = Field(description="Open contradictions the caller can resolve, at most 100.")


class ContradictionResolve(BaseModel):
    """A reviewer's decision. Contexts and revisions follow the order of ``facts``."""

    resolution: Resolution
    revisions: list[str] = Field(
        min_length=2,
        max_length=2,
        description="The review revision of each fact as read: a change since gives 409.",
    )
    winner_id: uuid.UUID | None = Field(default=None, description="Keep and supersede.")
    effective_on: date | None = Field(default=None, description="Supersede.")
    first_context: Context | None = Field(default=None, description="Both: required.")
    second_context: Context | None = Field(default=None, description="Both: required.")
    merged_text: Body | None = Field(default=None, description="Merge.")
