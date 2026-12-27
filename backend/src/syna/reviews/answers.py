"""Keeping or removing somebody. What removing does is of the functions that change access."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.errors import ApiError
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.reviews import lists, running
from syna.reviews.models import AccessReview, AccessReviewEntry, AccessReviewList, Answer, ListKind
from syna.workspaces import groups
from syna.workspaces import service as workspaces
from syna.workspaces.groups import GroupPerson, GroupUpdate
from syna.workspaces.models import WorkspaceMember


async def give(
    session: AsyncSession,
    principal: Principal,
    caller: WorkspaceAccess,
    entry_id: uuid.UUID,
    *,
    keep: bool,
) -> None:
    """Answer for one person. The caller commits: a removal and its answer are saved together."""
    mine = lists.answerable(principal, caller.workspace_id)
    row = (
        await session.execute(
            select(AccessReviewEntry, AccessReviewList, AccessReview)
            .join(AccessReviewList, AccessReviewList.id == AccessReviewEntry.list_id)
            .join(AccessReview, AccessReview.id == AccessReviewList.review_id)
            .where(AccessReviewEntry.id == entry_id, AccessReviewEntry.id.in_(mine))
            .with_for_update(of=AccessReviewEntry)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise ApiError(404, "access_review.not_found", "Nothing to answer here")
    entry, listed, review = row
    there = await session.scalar(
        lists.entries_of(lists.still_held()).where(AccessReviewEntry.id == entry.id)
    )
    if entry.answer is Answer.REMOVE or not there:
        raise ApiError(409, "access_review.gone", "They no longer have this access")
    if not keep:
        workspaces.ensure_not_oneself(
            Role.VIEWER if entry.user_id == principal.user_id else Role.OWNER
        )
        await _remove(session, principal, caller, listed, entry.user_id)
    entry.answer = Answer.KEEP if keep else Answer.REMOVE
    entry.answered_by_id = principal.user_id
    entry.answered_by = await session.scalar(select(User.name).where(User.id == principal.user_id))
    entry.answered_at = func.now()
    await session.flush()
    await running.finish_if_done(session, review)


async def _remove(
    session: AsyncSession,
    principal: Principal,
    caller: WorkspaceAccess,
    listed: AccessReviewList,
    user_id: uuid.UUID,
) -> None:
    if listed.kind is ListKind.GROUP:
        await _from_group(session, principal, caller, listed.target_id, user_id)
    elif listed.kind is ListKind.PROJECT:
        project = await permissions.require_project_access(
            session, principal, listed.target_id, Role.ADMIN
        )
        await workspaces.remove_project_member(session, project, user_id)
    else:
        role = await session.scalar(
            select(WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == caller.workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        manages = role is not None and role.at_least(Role.ADMIN)
        # They stay in the workspace, as somebody who reads and writes.
        await workspaces.update_member(
            session,
            caller,
            user_id,
            role=Role.EDITOR if manages else None,
            clearance_rank=None,
            status=None,
            duties=[],
            principal=principal,
        )


async def _from_group(
    session: AsyncSession,
    principal: Principal,
    caller: WorkspaceAccess,
    group_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    group = next((g for g in await groups.list_groups(session, caller) if g.id == group_id), None)
    if group is None:
        raise ApiError(409, "access_review.gone", "They no longer have this access")
    kept = group.model_dump(include=set(groups.GroupState.model_fields) - {"people"})
    change = GroupUpdate(
        **kept | {"people_duty_adds": None},
        people=[
            GroupPerson(**person.model_dump(include=set(GroupPerson.model_fields)))
            for person in group.people
            if person.user_id != user_id
        ],
        revision=group.revision,
    )
    # Taking one person out is what was asked: what they lose with it is confirmed here.
    try:
        async with session.begin_nested():
            await groups.update(session, principal, caller, group_id, change)
    except ApiError as error:
        if error.code != "group.confirmation_required":
            raise
        change.confirm = error.params["change"]["confirm"]
        await groups.update(session, principal, caller, group_id, change)
