"""Who has accesses to check is told, and told again: only while something waits for them."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, literal, null, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, weblinks
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import Principal
from syna.reviews import lists
from syna.reviews.models import AccessReview, AccessReviewEntry
from syna.workspaces.models import Workspace, WorkspaceMember

KIND = "access_review"
ENDED = "access_review_ended"


class _ReviewSource:
    name = KIND
    path = staticmethod(weblinks.access_review)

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
            review_id: registry.Rendered(place=name, excerpt=None, path=self.path(slug))
            for review_id, name, slug in rows
        }
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


class _EndedSource(_ReviewSource):
    """A review that ended, for the owners."""

    name = ENDED
    path = staticmethod(weblinks.access_reviews)

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        reached = permissions.workspace_scope(principal, workspace_id=workspace_id).subquery()
        owned = select(reached.c.workspace_id).where(reached.c.role == permissions.Role.OWNER)
        return select(AccessReview.id).where(
            literal(principal.token_id is None),
            AccessReview.finished_at.is_not(None),
            AccessReview.workspace_id.in_(owned),
        )


registry.register_source(_ReviewSource())
registry.register_source(_EndedSource())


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


async def ended(session: AsyncSession, review: AccessReview) -> None:
    owners = permissions.workspace_members_with_access(review.workspace_id).where(
        WorkspaceMember.role == permissions.Role.OWNER
    )
    ref = registry.Ref(ENDED, review.id)
    created = await registry.create(
        session,
        registry.Notice(
            kind=ENDED,
            workspace_id=review.workspace_id,
            user_ids=set(await session.scalars(owners)),
            source=ref,
            target=ref,
        ),
    )
    await registry.publish(session, created)
