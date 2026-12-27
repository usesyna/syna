"""Who has accesses to check is told, and told again: only while something waits for them."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, null, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import weblinks
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal
from syna.reviews import lists
from syna.reviews.models import AccessReview, AccessReviewEntry
from syna.workspaces.models import Workspace

KIND = "access_review"


class _ReviewSource:
    name = KIND

    def tenancy(self) -> Select:
        return select(AccessReview.id, AccessReview.workspace_id, null().label("project_id"))

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        mine = lists.answerable(principal, workspace_id)
        return (
            lists.entries_of(AccessReview.id)
            .where(AccessReviewEntry.id.in_(mine), lists.waiting())
            .distinct()
        )

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            ids = self.readable(principal, workspace_id).where(AccessReview.id == source_id)
            if await session.scalar(ids.limit(1)) is not None:
                found.add(user_id)
        return found

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        return set()

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, registry.Rendered]:
        ids = {item.source_id for item in notifications}
        rows = await session.execute(
            select(AccessReview.id, Workspace.name, Workspace.slug)
            .join(Workspace, Workspace.id == AccessReview.workspace_id)
            .where(AccessReview.id.in_(ids), AccessReview.id.in_(self.readable(principal, None)))
        )
        shown = {
            review_id: registry.Rendered(
                place=name, excerpt=None, path=weblinks.access_review(slug)
            )
            for review_id, name, slug in rows
        }
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


registry.register_source(_ReviewSource())


async def send(
    session: AsyncSession, review: AccessReview, user_ids: Collection[uuid.UUID]
) -> None:
    created = await registry.create(
        session,
        registry.Notice(
            kind=KIND,
            workspace_id=review.workspace_id,
            user_ids=user_ids,
            source=registry.Ref(KIND, review.id),
            # Once for each stage: a reminder is another notice.
            target=registry.Ref(KIND, uuid.uuid5(review.id, str(review.stage))),
        ),
    )
    await registry.publish(session, created)
