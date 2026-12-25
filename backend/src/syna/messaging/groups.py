"""Groups of people mentioned together, such as ``@design``.

The admins of a workspace keep them, every member mentions them with ``[[group:<id>]]``.
A group gives access to nothing: a mention of it notifies each of its people as a mention
by name would, so only those who can read the conversation.
"""

import re
import uuid
from collections.abc import Collection, Iterable
from typing import Annotated, Any

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.errors import ApiError, raise_on_unique
from syna.messaging.models import MentionGroup

MAX_GROUPS = 100
MAX_PEOPLE = 200
NAME = re.compile(r"^[^\W_][\w.-]{0,47}$")
RESERVED = {"everyone", "here", "syna"}

GroupName = Annotated[str, Field(max_length=64, description="Like `design`: one word.")]
GroupPeople = Annotated[
    list[uuid.UUID], Field(max_length=MAX_PEOPLE, description="Members of the workspace.")
]


class MentionGroupIn(BaseModel):
    name: GroupName
    member_ids: GroupPeople


class MentionGroupUpdate(MentionGroupIn):
    before: MentionGroupIn | None = Field(
        default=None,
        description="The group as it was read. Answers 409 `mention_group.changed` when it "
        "is different now.",
    )


class MentionGroupOut(BaseModel):
    id: uuid.UUID
    name: str
    member_ids: list[uuid.UUID] = Field(description="Those still in the workspace.")


def _name(name: str) -> str:
    name = name.strip().removeprefix("@").lower()
    if not NAME.fullmatch(name) or name in RESERVED:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "mention_group.invalid_name",
            "A name is one word of up to 48 letters, digits, dots, dashes or underscores",
        )
    return name


def _name_taken() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT, "mention_group.name_taken", "Another group has this name"
    )


async def _people(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> list[uuid.UUID]:
    members = await permissions.members_with_access(session, workspace_id, set(user_ids))
    unknown = set(user_ids) - set(members)
    if unknown:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "mention_group.not_a_member",
            "Only members of the workspace go in a group",
        )
    return list(dict.fromkeys(user_ids))


async def out(session: AsyncSession, groups: Iterable[MentionGroup]) -> list[MentionGroupOut]:
    groups = list(groups)
    if not groups:
        return []
    everyone = {user_id for group in groups for user_id in group.member_ids}
    members = await permissions.members_with_access(session, groups[0].workspace_id, everyone)
    return [
        MentionGroupOut(
            id=group.id,
            name=group.name,
            member_ids=[user_id for user_id in group.member_ids if user_id in members],
        )
        for group in groups
    ]


async def list_groups(session: AsyncSession, workspace_id: uuid.UUID) -> list[MentionGroupOut]:
    return await out(
        session,
        await session.scalars(
            select(MentionGroup)
            .where(MentionGroup.workspace_id == workspace_id)
            .order_by(MentionGroup.name)
        ),
    )


async def get(session: AsyncSession, workspace_id: uuid.UUID, group_id: uuid.UUID) -> MentionGroup:
    group = await session.scalar(
        select(MentionGroup)
        .where(MentionGroup.id == group_id, MentionGroup.workspace_id == workspace_id)
        .with_for_update()
    )
    if group is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "mention_group.not_found", "Group not found")
    return group


async def _emit(session: AsyncSession, group: MentionGroup, action: str) -> None:
    await events.emit(
        session,
        f"mention_group.{action}",
        workspace_id=group.workspace_id,
        target_type="mention_group",
        target_id=group.id,
        metadata={"name": group.name, "count": len(group.member_ids)},
    )


async def create(
    session: AsyncSession, workspace_id: uuid.UUID, payload: MentionGroupIn
) -> MentionGroup:
    count = await session.scalar(
        select(func.count()).where(MentionGroup.workspace_id == workspace_id)
    )
    if (count or 0) >= MAX_GROUPS:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "mention_group.too_many",
            f"A workspace has at most {MAX_GROUPS} groups",
            params={"max": MAX_GROUPS},
        )
    group = MentionGroup(
        workspace_id=workspace_id,
        name=_name(payload.name),
        member_ids=await _people(session, workspace_id, payload.member_ids),
    )
    session.add(group)
    with raise_on_unique({"uq_mention_groups_workspace_id_name": _name_taken}):
        await session.flush()
    await _emit(session, group, "create")
    return group


async def update(
    session: AsyncSession,
    group: MentionGroup,
    payload: MentionGroupIn,
    *,
    before: MentionGroupIn | None = None,
) -> None:
    # Who left the workspace meanwhile is dropped, not refused.
    known = set(group.member_ids)
    current = await permissions.members_with_access(session, group.workspace_id, known)
    gone = known - set(current)
    if before is not None and (
        before.name != group.name or set(before.member_ids) - gone != known - gone
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "mention_group.changed",
            "The group has changed meanwhile: look again",
        )
    group.name = _name(payload.name)
    group.member_ids = await _people(
        session,
        group.workspace_id,
        [user_id for user_id in payload.member_ids if user_id not in gone],
    )
    with raise_on_unique({"uq_mention_groups_workspace_id_name": _name_taken}):
        await session.flush()
    await _emit(session, group, "update")


async def remove(session: AsyncSession, group: MentionGroup) -> None:
    """Messages that mention it keep the mention, which reaches nobody from now on."""
    await session.delete(group)
    await session.flush()
    await _emit(session, group, "delete")


# --- Mentions ---------------------------------------------------------------


def _ids(mentions: Iterable[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(mention["id"]) for mention in mentions if mention["type"] == "group"}


async def _mentioned(
    session: AsyncSession, workspace_id: uuid.UUID, mentions: Iterable[dict[str, Any]]
) -> list[MentionGroup]:
    ids = _ids(mentions)
    if not ids:
        return []
    return list(
        await session.scalars(
            select(MentionGroup).where(
                MentionGroup.id.in_(ids), MentionGroup.workspace_id == workspace_id
            )
        )
    )


async def names(
    session: AsyncSession, workspace_id: uuid.UUID, mentions: Iterable[dict[str, Any]]
) -> dict[uuid.UUID, str]:
    """The names of the groups mentioned, for :func:`references.with_names`."""
    return {group.id: group.name for group in await _mentioned(session, workspace_id, mentions)}


async def people(
    session: AsyncSession, workspace_id: uuid.UUID, mentions: Iterable[dict[str, Any]]
) -> set[uuid.UUID]:
    """The members of the workspace in the groups mentioned."""
    found = {
        user_id
        for group in await _mentioned(session, workspace_id, mentions)
        for user_id in group.member_ids
    }
    return set(await permissions.members_with_access(session, workspace_id, found))
