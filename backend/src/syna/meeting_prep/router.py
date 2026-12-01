"""The prep page of a meeting imported from a calendar."""

import uuid

from fastapi import APIRouter

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.meeting_prep import service
from syna.meeting_prep.schemas import MeetingPrep

router = APIRouter(tags=["meeting-prep"])


@router.get("/memory/items/{item_id}/prep", responses=responses(404))
async def get_meeting_prep(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MeetingPrep:
    """What the memory knows before a meeting of a calendar, for the caller.

    The facts about each attendee and about the topic, related items and pages, the
    previous meetings with the same people and their action items still open. It is
    computed for the caller at every request, through their access: each entry cites an
    item they can read. 404 `meeting_prep.not_a_meeting` for an item that is not an event
    of a calendar.
    """
    return await service.prep(session, principal, item_id)
