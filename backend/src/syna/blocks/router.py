"""The people a person blocked."""

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel

from syna import realtime
from syna.auth.principal import SessionPrincipalDep, allow_guests
from syna.avatars.service import sees
from syna.blocks import service
from syna.db import SessionDep
from syna.errors import ApiError, responses

router = APIRouter(tags=["blocks"])


class BlockedPerson(BaseModel):
    user_id: uuid.UUID
    name: str
    avatar_url: str | None
    blocked_at: datetime


@router.get("/me/blocks")
async def list_blocked_people(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[BlockedPerson]:
    return [
        BlockedPerson(
            user_id=user.id, name=user.name, avatar_url=user.avatar_url, blocked_at=blocked_at
        )
        for user, blocked_at in await service.list_blocked(session, principal.user_id)
    ]


@router.put(
    "/me/blocks/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def block_person(
    user_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Block a person the caller sees. They are not told."""
    if not (await service.is_person(session, user_id) and await sees(session, principal, user_id)):
        raise ApiError(status.HTTP_404_NOT_FOUND, "user.not_found", "User not found")
    await service.block(session, principal.user_id, user_id)
    await _changed(session, principal.user_id)
    await session.commit()


@router.delete("/me/blocks/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unblock_person(
    user_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    """Unblock a person. The answer is the same when they were not blocked."""
    await service.unblock(session, principal.user_id, user_id)
    await _changed(session, principal.user_id)
    await session.commit()


async def _changed(session: SessionDep, user_id: uuid.UUID) -> None:
    """Tell the other screens of the person, and nobody else."""
    await realtime.publish(session, "blocks.changed", {}, realtime.to_users([user_id]))


allow_guests(list_blocked_people, block_person, unblock_person)
