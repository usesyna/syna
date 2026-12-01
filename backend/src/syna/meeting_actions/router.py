"""Action items of a meeting: the proposals, and approving them into a database."""

import uuid

from fastapi import APIRouter, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.meeting_actions import service
from syna.meeting_actions.schemas import (
    MeetingActions,
    MeetingActionsApprove,
    MeetingActionsApproved,
)

router = APIRouter(tags=["meeting-actions"])


@router.get("/memory/items/{item_id}/action-items", responses=responses(404))
async def list_meeting_action_items(
    item_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> MeetingActions:
    """The action items written in a meeting, and the databases they can be approved into.

    Nothing is created by reading: an action item is a proposal until a person approves it.
    Owners are matched by name to the members of the workspace.
    """
    return await service.proposals(session, principal, item_id)


@router.post(
    "/memory/items/{item_id}/action-items",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404, 409, 422),
)
async def approve_meeting_action_items(
    item_id: uuid.UUID,
    payload: MeetingActionsApprove,
    principal: PrincipalDep,
    session: SessionDep,
) -> MeetingActionsApproved:
    """Create a row of a database for each approved action item (editors of the database).

    Each row cites the meeting. It takes the level of the database, or the level of the
    meeting when that is higher, so the text of a meeting never becomes more widely
    readable than the meeting itself. The approver is named as the reporter of the row when
    the database has such a property. An action item that already became a row, or a database
    that is not a tracker (a person and a status property), answers 409.
    """
    approved = await service.approve(session, principal, item_id, payload)
    await session.commit()
    return approved
