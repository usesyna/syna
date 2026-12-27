"""Who asked is shown to who answers; who asked is told when they can open it."""

import uuid
from collections.abc import Collection

from sqlalchemy import Select, and_, case, literal, null, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions, weblinks
from syna.notifications import registry
from syna.notifications.models import Notification
from syna.permissions import UNLIMITED_CLEARANCE, Principal, Role
from syna.requests import things
from syna.requests.models import AccessRequest, RequestStatus, ThingKind
from syna.workspaces import people
from syna.workspaces.models import Project, Workspace, WorkspaceMember

SOURCE = "access_request"
ASKED = "access_requested"
GIVEN = "access_given"

#: The person who asked, while they are in the workspace.
asker_is_in = (
    select(WorkspaceMember.id)
    .where(
        WorkspaceMember.workspace_id == AccessRequest.workspace_id,
        WorkspaceMember.user_id == AccessRequest.user_id,
        permissions.HAS_ACCESS,
    )
    .correlate(AccessRequest)
    .exists()
)


def readable_requests(principal: Principal, workspace_id: uuid.UUID | None = None) -> Select:
    """``SELECT request, title, kept_for, project, level_rank, workspace`` of the open requests the
    principal answers, and of their own that were granted. A token reads none."""

    def among(kind: ThingKind) -> Select:
        return select(AccessRequest.target_id).where(
            AccessRequest.kind == kind,
            AccessRequest.status.in_((RequestStatus.OPEN, RequestStatus.APPROVED)),
        )

    found = things.seen(principal, among, workspace_id).subquery()
    me = principal.user_id
    stmt = (
        select(
            AccessRequest,
            found.c.title,
            found.c.kept_for,
            Project,
            found.c.level_rank,
            Workspace,
        )
        .join(
            found,
            and_(
                found.c.kind == AccessRequest.kind,
                found.c.id == AccessRequest.target_id,
                found.c.workspace_id == AccessRequest.workspace_id,
            ),
        )
        .join(Project, Project.id == found.c.project_id)
        .join(Workspace, Workspace.id == AccessRequest.workspace_id)
        .where(
            literal(principal.token_id is None),
            or_(
                and_(
                    AccessRequest.status == RequestStatus.OPEN,
                    AccessRequest.user_id != me,
                    found.c.shares,
                    asker_is_in,
                ),
                and_(AccessRequest.status == RequestStatus.APPROVED, AccessRequest.user_id == me),
            ),
        )
    )
    if workspace_id is not None:
        stmt = stmt.where(AccessRequest.workspace_id == workspace_id)
    return stmt


async def above_their_clearance(session: AsyncSession, request: AccessRequest) -> bool:
    clearance = await session.scalar(
        select(
            case(
                (WorkspaceMember.role == Role.OWNER, UNLIMITED_CLEARANCE),
                else_=WorkspaceMember.clearance_rank,
            )
        ).where(
            WorkspaceMember.workspace_id == request.workspace_id,
            WorkspaceMember.user_id == request.user_id,
        )
    )
    level = await things.level_of(session, request.kind, request.target_id)
    return level > (clearance or 0)


class _RequestSource:
    name = SOURCE

    def tenancy(self) -> Select:
        return select(AccessRequest.id, AccessRequest.workspace_id, null().label("project_id"))

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        return readable_requests(principal, workspace_id).with_only_columns(AccessRequest.id)

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        found = set()
        asker = await session.scalar(
            select(AccessRequest.user_id).where(AccessRequest.id == source_id)
        )
        for user_id in user_ids:
            principal = Principal(user_id=user_id, two_step_verified=True)
            if await people.unknown(session, principal, [asker]):
                continue
            ids = self.readable(principal, workspace_id).where(AccessRequest.id == source_id)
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
        rows = await session.execute(readable_requests(principal).where(AccessRequest.id.in_(ids)))
        rows = rows.all()
        unknown = await people.unknown(session, principal, [row[0].user_id for row in rows])
        shown = {}
        for request, title, _, project, level_rank, workspace in rows:
            if request.user_id in unknown:
                continue
            given = request.status is RequestStatus.APPROVED
            shown[request.id] = registry.Rendered(
                place=title or None,
                excerpt=None if given else request.note,
                path=things.path(request.kind, request.target_id, workspace.slug, project.slug)
                if given
                else weblinks.access_request(workspace.slug, request.id),
                level_rank=level_rank,
            )
        return {item.id: shown[item.source_id] for item in notifications if item.source_id in shown}


source = _RequestSource()
registry.register_source(source)


async def _send(
    session: AsyncSession, request: AccessRequest, kind: str, user_ids, actor_id=None
) -> None:
    ref = registry.Ref(SOURCE, request.id)
    created = await registry.create(
        session,
        registry.Notice(
            kind=kind,
            workspace_id=request.workspace_id,
            user_ids=user_ids,
            source=ref,
            target=ref,
            actor_id=actor_id,
        ),
    )
    await registry.publish(session, created)


async def asked(session: AsyncSession, request: AccessRequest, who: Collection[uuid.UUID]) -> None:
    await _send(session, request, ASKED, who, request.user_id)


async def given(session: AsyncSession, request: AccessRequest) -> None:
    """Not who gave it: they may not know of them."""
    await _send(session, request, GIVEN, [request.user_id])
