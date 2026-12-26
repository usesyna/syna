"""Sources that disagree over REST: the review queue, its history and the decisions."""

import base64
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.contradictions import service
from syna.contradictions.models import Status
from syna.contradictions.schemas import (
    ContradictionCount,
    ContradictionOut,
    ContradictionPage,
    ContradictionResolve,
)
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.memory import access, dating
from syna.permissions import Principal
from syna.workspaces import people

router = APIRouter(tags=["contradictions"])


class ContradictionFilters(BaseModel):
    status: Status = Status.OPEN
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    item_id: uuid.UUID | None = Field(default=None, description="Only the pairs of this item.")
    resolvable: bool = Field(default=False, description="Only what the caller can resolve.")
    current_only: bool = Field(
        default=False, description="Only pairs whose sources still read as they were compared."
    )
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=100)


def _encode(key: tuple[datetime, uuid.UUID]) -> str:
    return base64.urlsafe_b64encode(f"{key[0].isoformat()}|{key[1]}".encode()).decode()


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        at, pair_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(at), uuid.UUID(pair_id)
    except ValueError:
        raise ApiError(422, "contradiction.cursor", "Invalid cursor") from None


async def _out(session, principal: Principal, pairs: list[service.Pair]) -> list[ContradictionOut]:
    facts = [fact for pair in pairs for fact in (pair.first, pair.second)]
    ids = [fact.id for fact in facts]
    evidence = await access.evidence_of(session, principal, ids) if ids else {}
    dates = await dating.dates(session, ids)
    names = await people.authors(session, principal, facts)
    authors = {fact.id: name for fact, name in zip(facts, names, strict=True)}
    return [ContradictionOut.of(pair, evidence, dates, authors) for pair in pairs]


@router.get("/memory/contradictions")
async def list_contradictions(
    filters: Annotated[ContradictionFilters, Query()], principal: PrincipalDep, session: SessionDep
) -> ContradictionPage:
    """Facts and other sources that disagree, when the caller can read both: open ones newest
    first, or the decisions taken on them, newest first."""
    pairs = await service.list_pairs(
        session,
        principal,
        status=filters.status,
        workspace_id=filters.workspace_id,
        project_id=filters.project_id,
        item_id=filters.item_id,
        resolvable=filters.resolvable,
        current_only=filters.current_only,
        before=_decode(filters.cursor) if filters.cursor else None,
        limit=filters.limit + 1,
    )
    page = pairs[: filters.limit]
    more = len(pairs) > filters.limit
    return ContradictionPage(
        items=await _out(session, principal, page),
        next_cursor=_encode(service.sort_key(page[-1])) if more else None,
    )


@router.get("/memory/contradictions/count")
async def count_contradictions(
    principal: PrincipalDep,
    session: SessionDep,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> ContradictionCount:
    """Open contradictions the caller can resolve."""
    count = await service.count_open(
        session, principal, workspace_id=workspace_id, project_id=project_id
    )
    return ContradictionCount(count=count)


@router.get("/memory/contradictions/{contradiction_id}", responses=responses(404))
async def get_contradiction(
    contradiction_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ContradictionOut:
    pair = await service.get_pair(session, principal, contradiction_id)
    return (await _out(session, principal, [pair]))[0]


@router.post(
    "/memory/contradictions/{contradiction_id}/resolve", responses=responses(403, 404, 409)
)
async def resolve_contradiction(
    contradiction_id: uuid.UUID,
    payload: ContradictionResolve,
    principal: PrincipalDep,
    session: SessionDep,
) -> ContradictionOut:
    """Supersede one by the other from a date, or keep both with the context in which each
    holds or because they do not contradict each other. Two facts of one project: also keep
    one of them, or merge them into a new fact. For who edits the project of both, in a
    browser session.

    Revisions and contexts follow the order of ``facts`` as the API lists them."""
    pair = await service.get_pair(session, principal, contradiction_id, outdated=True)
    order = [fact.id for fact in sorted((pair.first, pair.second), key=_age)]
    decision = service.Decision(
        resolution=payload.resolution,
        revisions=dict(zip(order, payload.revisions, strict=True)),
        winner_id=payload.winner_id,
        effective_on=payload.effective_on,
        contexts=dict(zip(order, (payload.first_context, payload.second_context), strict=True)),
        merged_text=payload.merged_text,
        no_conflict=payload.no_conflict,
    )
    resolved = await service.resolve(session, principal, contradiction_id, decision)
    out = (await _out(session, principal, [resolved]))[0]
    await session.commit()
    return out


@router.post("/memory/contradictions/{contradiction_id}/reopen", responses=responses(403, 404, 409))
async def reopen_contradiction(
    contradiction_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> ContradictionOut:
    """Undo the last decision: the pair is open again, and a fact it set aside is approved
    again (who may decide it, browser session)."""
    reopened = await service.reopen(session, principal, contradiction_id)
    out = (await _out(session, principal, [reopened]))[0]
    await session.commit()
    return out


def _age(item) -> tuple[datetime, uuid.UUID]:
    return item.created_at, item.id
