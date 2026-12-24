"""The caller's own drafts, for their other devices."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.db import SessionDep
from syna.errors import responses
from syna.messaging import drafts
from syna.permissions import ensure_browser_session

router = APIRouter()


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    content: dict[str, Any] | None = Field(description="Null once it was sent or emptied.")
    saved_at: datetime


class DraftSave(BaseModel):
    key: str = Field(max_length=220, description="The key the web app keeps the draft under.")
    content: dict[str, Any] | None = Field(description="Null once it was sent or emptied.")
    saved_at: AwareDatetime = Field(description="When it was written: the last one is kept.")


@router.get("/me/drafts")
async def list_drafts(principal: SessionPrincipalDep, session: SessionDep) -> list[DraftOut]:
    """The messages the caller started and did not send, on any device."""
    ensure_browser_session(principal)
    return [
        DraftOut.model_validate(row) for row in await drafts.of_person(session, principal.user_id)
    ]


@router.put("/me/drafts", status_code=status.HTTP_204_NO_CONTENT, responses=responses(422))
async def save_draft(
    payload: DraftSave, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Keep a draft, unless a later one is already there."""
    ensure_browser_session(principal)
    await drafts.save(session, principal.user_id, payload.key, payload.content, payload.saved_at)
    await session.commit()


allow_guests(list_drafts, save_draft)
