"""Asking for access, and answering."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Response, status
from pydantic import BaseModel, Field, StringConstraints

from syna import jobs
from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.requests import asking, deciding
from syna.requests.deciding import AccessRequestOut, AddToGroup, Decline, LetRead

router = APIRouter(tags=["access requests"])

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=asking.NOTE_MAX)]


class AskForAccess(BaseModel):
    path: str = Field(
        min_length=1, max_length=1000, description="Of the page nobody opened, from the root."
    )
    note: Note | None = None


@router.post(
    "/access-requests",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
    responses=responses(429),
)
async def ask_for_access(
    payload: AskForAccess, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Ask who looks after something to open it. The answer is the same whether it exists or
    not, and whether anyone was told."""
    wait = asking.hourly.hit(str(principal.user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "access_request.too_many",
            "You asked for many things in the last hour: try again later",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
    await jobs.enqueue(
        session,
        asking.ASK,
        user_id=principal.user_id,
        path=payload.path,
        note=payload.note or None,
    )
    await session.commit()


@router.get("/access-requests/{request_id}", responses=responses(404))
async def get_access_request(
    request_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AccessRequestOut:
    """An open request, for who may answer it, with what they can answer."""
    return await deciding.read(session, principal, request_id)


@router.post(
    "/access-requests/{request_id}/answer",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409, 422),
)
async def answer_access_request(
    request_id: uuid.UUID,
    payload: Annotated[LetRead | AddToGroup | Decline, Body(discriminator="answer")],
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> None:
    """Let them read it, add them to a group that opens it, or say no. The person is told
    only when they can open it."""
    await deciding.decide(session, principal, request_id, payload)


allow_guests(ask_for_access)
