"""Groups of people mentioned together, such as ``@design``.

The admins of a workspace keep them, every member mentions them with ``[[group:<id>]]``.
A mention of it gives access to nothing: it notifies each of its people as a mention by name
would, so only those who can read the conversation.

A group that opens something is changed only by a person, in ``syna.workspaces.groups``.
"""

import re
import uuid
from collections.abc import Collection, Iterable
from typing import Annotated, Any

from fastapi import status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.errors import ApiError, raise_on_unique
from syna.permissions import Principal
from syna.workspaces import access
from syna.workspaces import people as known_people
from syna.workspaces.groups import MAX_GROUPS, MAX_PEOPLE, RESERVED
from syna.workspaces.models import Group, GroupMember

NAME = re.compile(r"^[^\W_][\w.-]{0,47}$")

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


async def _in_groups(
    session: AsyncSession, group_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """The people of each group, in the order they were put in it."""
    found: dict[uuid.UUID, list[uuid.UUID]] = {group_id: [] for group_id in group_ids}
    for group_id, user_id in await session.execute(
        select(GroupMember.group_id, GroupMember.user_id)
        .where(
            GroupMember.group_id.in_(group_ids),
            or_(GroupMember.ends_at.is_(None), GroupMember.ends_at > func.now()),
        )
        .order_by(GroupMember.position, GroupMember.id)
    ):
        found[group_id].append(user_id)
    return found


async def out(
    session: AsyncSession, principal: Principal, groups: Iterable[Group]
) -> list[MentionGroupOut]:
    """The groups the caller may know of: for an external person their own, with only the
    people they know."""
    groups = list(groups)
    if not groups:
        return []
    people = await _in_groups(session, [group.id for group in groups])
    everyone = {user_id for user_ids in people.values() for user_id in user_ids}
    members = await permissions.members_with_access(session, groups[0].workspace_id, everyone)
    known = await known_people.seen(session, principal, groups[0].workspace_id)
    if known is not None:
        members &= known
        groups = [group for group in groups if principal.user_id in people[group.id]]
    return [
        MentionGroupOut(
            id=group.id,
            name=group.name,
            member_ids=[user_id for user_id in people[group.id] if user_id in members],
        )
        for group in groups
    ]


async def list_groups(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[MentionGroupOut]:
    return await out(
        session,
        principal,
        await session.scalars(
            select(Group).where(Group.workspace_id == workspace_id).order_by(Group.name)
        ),
    )


async def get(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, group_id: uuid.UUID
) -> Group:
    """The group, to change it as one that is only mentioned."""
    group = await session.scalar(
        select(Group)
        .where(Group.id == group_id, Group.workspace_id == workspace_id)
        .with_for_update()
    )
    if group is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "mention_group.not_found", "Group not found")
    if await access.opens_something(session, group):
        permissions.ensure_browser_session(principal)
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "mention_group.opens_access",
            "This group opens projects to its people: change it in Settings, People",
        )
    return group


async def _emit(session: AsyncSession, group: Group, action: str, count: int) -> None:
    await events.emit(
        session,
        f"mention_group.{action}",
        workspace_id=group.workspace_id,
        target_type="mention_group",
        target_id=group.id,
        metadata={"name": group.name, "count": count},
    )


async def create(session: AsyncSession, workspace_id: uuid.UUID, payload: MentionGroupIn) -> Group:
    count = await session.scalar(select(func.count()).where(Group.workspace_id == workspace_id))
    if (count or 0) >= MAX_GROUPS:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "mention_group.too_many",
            f"A workspace has at most {MAX_GROUPS} groups",
            params={"max": MAX_GROUPS},
        )
    group = Group(workspace_id=workspace_id, name=_name(payload.name))
    people = await _people(session, workspace_id, payload.member_ids)
    session.add(group)
    with raise_on_unique({"uq_groups_workspace_id_name": _name_taken}):
        await session.flush()
    await access.set_group_people(session, group, people)
    await _emit(session, group, "create", len(people))
    return group


async def update(
    session: AsyncSession,
    group: Group,
    payload: MentionGroupIn,
    *,
    before: MentionGroupIn | None = None,
) -> None:
    # Who left the workspace meanwhile is dropped, not refused.
    known = set((await _in_groups(session, [group.id]))[group.id])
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
    if (name := _name(payload.name)) != group.name:
        group.name, group.title = name, None
    people = await _people(
        session,
        group.workspace_id,
        [user_id for user_id in payload.member_ids if user_id not in gone],
    )
    with raise_on_unique({"uq_groups_workspace_id_name": _name_taken}):
        await session.flush()
    await access.set_group_people(session, group, people)
    await _emit(session, group, "update", len(people))


async def remove(session: AsyncSession, group: Group) -> None:
    """Messages that mention it keep the mention, which reaches nobody from now on."""
    count = len((await _in_groups(session, [group.id]))[group.id])
    await access.remove_group(session, group)
    await _emit(session, group, "delete", count)


# --- Mentions ---------------------------------------------------------------


def _ids(mentions: Iterable[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(mention["id"]) for mention in mentions if mention["type"] == "group"}


async def _mentioned(
    session: AsyncSession, workspace_id: uuid.UUID, mentions: Iterable[dict[str, Any]]
) -> list[Group]:
    ids = _ids(mentions)
    if not ids:
        return []
    return list(
        await session.scalars(
            select(Group).where(Group.id.in_(ids), Group.workspace_id == workspace_id)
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
    groups = await _mentioned(session, workspace_id, mentions)
    found = await _in_groups(session, [group.id for group in groups])
    return set(
        await permissions.members_with_access(
            session, workspace_id, {user_id for user_ids in found.values() for user_id in user_ids}
        )
    )
