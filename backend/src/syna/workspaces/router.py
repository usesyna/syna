"""Workspaces with their settings, members, confidentiality levels and access overview."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status

from syna import permissions, realtime
from syna.auth import two_step
from syna.auth.principal import PrincipalDep, SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import (
    Duty,
    Principal,
    WorkspaceAccess,
    require_duty,
    require_instance_admin,
    require_workspace_role,
)
from syna.workspaces import groups, invites, projects, service, settings, switches, trash
from syna.workspaces.access import SAME
from syna.workspaces.changes import retried
from syna.workspaces.models import Role, WorkspaceKind
from syna.workspaces.schemas import (
    AccessOverview,
    LevelCreate,
    LevelOut,
    LevelUpdate,
    MemberOut,
    MemberUpdate,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspaceUpdate,
)
from syna.workspaces.settings import RuleModel, WorkspaceRules, WorkspaceSettings

workspaces_router = APIRouter(prefix="/workspaces", tags=["workspaces"])

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsGuest = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.GUEST))]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]
LooksAfterPeople = Annotated[WorkspaceAccess, Depends(require_duty(Duty.PEOPLE))]
LooksAfterSecurity = Annotated[WorkspaceAccess, Depends(require_duty(Duty.SECURITY))]


@workspaces_router.get("")
async def list_workspaces(principal: PrincipalDep, session: SessionDep) -> list[WorkspaceOut]:
    return await service.list_workspaces(session, principal)


@workspaces_router.post("", status_code=status.HTTP_201_CREATED, responses=responses(403, 409))
async def create_workspace(
    payload: WorkspaceCreate, principal: PrincipalDep, session: SessionDep
) -> WorkspaceOut:
    """Create a company workspace owned by the caller."""
    await permissions.ensure_can_create_workspace(session, principal)
    workspace = await service.create_workspace(
        session,
        name=payload.name,
        slug=payload.slug,
        kind=WorkspaceKind.COMPANY,
        owner_id=principal.user_id,
        time_zone=payload.time_zone,
    )
    await session.commit()
    return await service.read_workspace(session, principal, workspace.id)


@workspaces_router.get("/{workspace_id}")
async def get_workspace(
    access: AsGuest, principal: PrincipalDep, session: SessionDep
) -> WorkspaceOut:
    return await service.read_workspace(session, principal, access.workspace_id)


@workspaces_router.patch("/{workspace_id}", responses=responses(409))
async def update_workspace(
    payload: WorkspaceUpdate, access: AsAdmin, principal: PrincipalDep, session: SessionDep
) -> WorkspaceOut:
    workspace = await service.get_workspace(session, access.workspace_id)
    await service.update_workspace(
        session,
        workspace,
        name=payload.name,
        slug=payload.slug,
        icon=payload.icon,
        icon_set="icon" in payload.model_fields_set,
        page_display=payload.page_display,
    )
    await session.commit()
    return await service.read_workspace(session, principal, workspace.id)


# --- Settings ---------------------------------------------------------------


@workspaces_router.get("/{workspace_id}/settings")
async def get_workspace_settings(
    access: LooksAfterSecurity, session: SessionDep
) -> WorkspaceSettings:
    workspace = await service.get_workspace(session, access.workspace_id)
    return settings.get_settings(workspace)


@workspaces_router.get("/{workspace_id}/rules")
async def get_workspace_rules(access: AsMember, session: SessionDep) -> WorkspaceRules:
    """The settings that apply to the members, for every member to read.

    Required two-step verification, the most e-mails and push may carry, the external
    processing ceiling, calls, who adds emoji, publishes pages or invites guests, and which
    model each slot uses. No address, key or secret, nothing about other people: the full
    settings stay with owners and admins (``GET /settings``).
    """
    from syna.llm import settings as llm_settings

    workspace = await service.get_workspace(session, access.workspace_id)
    slots = await llm_settings.describe(session, workspace)
    models = [
        RuleModel(
            slot=slot.slot,
            configured=slot.configured,
            source=slot.source,
            provider=slot.provider,
            model=slot.model,
        )
        for slot in slots
    ]
    return settings.rules_of(settings.get_settings(workspace), models)


@workspaces_router.patch("/{workspace_id}/settings", responses=responses(409))
async def update_workspace_settings(
    payload: WorkspaceSettings,
    access: LooksAfterSecurity,
    principal: PrincipalDep,
    session: SessionDep,
    existing: Annotated[
        Literal["stop", "keep"],
        Query(
            description="When fewer people may do something: whether what the others have "
            "going stops, or goes on. Applications always stop."
        ),
    ] = "stop",
) -> WorkspaceSettings:
    """Change the settings present in the body; the others keep their value.

    Every setting is for owners and admins, but `require_two_step` (to turn it on) and
    `external_processing_max_rank`, which are also for who looks after security. Who may do
    what (`create_projects` and the others) is changed from a browser session.

    Turning ``require_two_step`` off needs a browser session and, with two-step
    verification on for the caller, a second step confirmed recently
    (``POST /auth/two-step/confirm``). Widening ``public_links`` or raising
    ``external_processing_max_rank`` needs a browser session too. Only an owner turns
    ``who_knows`` on.
    """
    if payload.require_two_step and not principal.two_step_verified:
        # The caller would lose access to the workspace with the next request.
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "settings.two_step_not_set_up",
            "Turn on two-step verification for your own account before requiring it",
        )
    workspace = await service.get_workspace(session, access.workspace_id, lock=True)
    if settings.indexes_more_messages(settings.get_settings(workspace), payload):
        permissions.ensure_browser_session(principal)
    turning_off = "require_two_step" in payload.model_fields_set and not payload.require_two_step
    if turning_off and settings.get_settings(workspace).require_two_step:
        if principal.token_id is not None:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "auth.session_required",
                "This endpoint requires a browser session",
            )
        await two_step.ensure_recently_confirmed(session, principal)
    if settings.widens(settings.get_settings(workspace), payload):
        permissions.ensure_browser_session(principal)
    if payload.call_database_id is not None:
        from syna.messaging import call_rows

        await call_rows.check_database(session, principal, workspace.id, payload.call_database_id)
    updated = await settings.update_settings(
        session, access, workspace, payload, keep=existing == "keep"
    )
    # What each may do is in what they are told of the workspace.
    await realtime.publish(session, "tenancy.changed", {}, realtime.to_workspace(workspace.id))
    await session.commit()
    return updated


@workspaces_router.post("/{workspace_id}/settings/preview", responses=responses(404))
async def preview_workspace_settings(
    payload: WorkspaceSettings, access: AsAdmin, _: SessionPrincipalDep, session: SessionDep
) -> list[switches.Stopping]:
    """What people have going and would stop, or be left going, if who may do what changed as
    the body says. Nothing changes."""
    workspace = await service.get_workspace(session, access.workspace_id)
    stopped = await settings.preview(session, workspace, payload)
    await session.rollback()
    return stopped


# --- Members ----------------------------------------------------------------


@workspaces_router.get("/{workspace_id}/members")
async def list_members(
    access: AsMember, principal: PrincipalDep, session: SessionDep
) -> list[MemberOut]:
    return await service.list_members(session, principal, access.workspace_id)


@workspaces_router.patch("/{workspace_id}/members/{user_id}", responses=responses(409))
async def update_member(
    user_id: uuid.UUID,
    payload: MemberUpdate,
    access: LooksAfterPeople,
    principal: PrincipalDep,
    session: SessionDep,
) -> MemberOut:
    """Change the role, the clearance or the status (active or suspended) of a member.

    Making someone an admin or owner, raising their clearance, or changing their projects,
    their last day or whether they are external needs a browser session. Only an owner makes
    somebody an admin or gives a duty. Who looks after the people changes the role between
    editor and viewer, the clearance and the status, within what they have themselves.
    """
    return await retried(
        session,
        principal,
        access,
        Role.VIEWER,
        lambda access: service.update_member(
            session,
            access,
            user_id,
            role=payload.role,
            clearance_rank=payload.clearance_rank,
            status=payload.status,
            all_projects=payload.all_projects,
            projects=payload.projects,
            before=payload.before,
            ends_on=payload.ends_on if "ends_on" in payload.model_fields_set else SAME,
            is_external=payload.is_external,
            duties=payload.duties,
            principal=principal,
        ),
        duty=Duty.PEOPLE,
    )


@workspaces_router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def remove_member(
    user_id: uuid.UUID, access: AsMember, principal: PrincipalDep, session: SessionDep
) -> None:
    """Remove a member (owners and admins), or leave the workspace (anyone, for themselves)."""
    if user_id == principal.user_id and principal.project_ids is not None:
        # Leaving ends access to every project of the workspace, beyond the token's own.
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.token_limited",
            "A token limited to projects cannot leave the workspace",
        )
    await retried(
        session,
        principal,
        access,
        Role.VIEWER,
        lambda access: service.remove_member(session, access, user_id),
    )


@workspaces_router.get("/{workspace_id}/access")
async def get_access_overview(access: LooksAfterPeople, session: SessionDep) -> AccessOverview:
    """Who can see what: every member with the projects they reach and their clearance. Who
    is not an admin is told only of the projects they reach themselves."""
    return await service.access_overview(session, access)


# --- Groups -----------------------------------------------------------------


@workspaces_router.get("/{workspace_id}/groups")
async def list_groups(access: AsMember, session: SessionDep) -> list[groups.GroupOut]:
    """The groups with what they open: all for owners, admins and who looks after the people,
    for others those they are responsible for. Groups to mention are in ``/mention-groups``."""
    return await groups.list_groups(session, access)


@workspaces_router.post(
    "/{workspace_id}/groups",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def create_group(
    payload: groups.GroupCreate,
    access: LooksAfterPeople,
    _: SessionPrincipalDep,
    session: SessionDep,
) -> groups.GroupOut:
    """A group that opens nothing yet."""
    created = await groups.create(session, access, payload)
    await session.commit()
    return created


@workspaces_router.post(
    "/{workspace_id}/groups/{group_id}/preview", responses=responses(403, 404, 409, 422)
)
async def preview_group(
    group_id: uuid.UUID,
    payload: groups.GroupUpdate,
    access: AsMember,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> groups.GroupChange:
    """Who would gain and lose what, without changing anything."""
    _, change = await groups.update(session, principal, access, group_id, payload, dry_run=True)
    await session.rollback()
    return change


@workspaces_router.put("/{workspace_id}/groups/{group_id}", responses=responses(403, 404, 409, 422))
async def update_group(
    group_id: uuid.UUID,
    payload: groups.GroupUpdate,
    access: AsMember,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> groups.GroupOut:
    """Leave the group exactly as the body says.

    When somebody's access changes with it, ``confirm`` has to be that of the change that
    was shown (``preview``): otherwise 409 ``group.confirmation_required``, with the change
    in ``params.change``.
    """
    updated, _ = await retried(
        session,
        principal,
        access,
        Role.VIEWER,
        lambda access: groups.update(session, principal, access, group_id, payload),
    )
    assert updated is not None
    return updated


@workspaces_router.delete(
    "/{workspace_id}/groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409),
)
async def delete_group(
    group_id: uuid.UUID,
    access: AsAdmin,
    principal: SessionPrincipalDep,
    session: SessionDep,
    confirm: str | None = None,
) -> None:
    """Delete a group. When somebody loses access with it, the first answer is 409
    ``group.confirmation_required``, with what they lose in ``params.change``."""
    await retried(
        session,
        principal,
        access,
        Role.ADMIN,
        lambda access: groups.remove(session, principal, access, group_id, confirm=confirm),
    )


# --- Confidentiality levels -------------------------------------------------


@workspaces_router.get("/{workspace_id}/levels")
async def list_levels(access: AsMember, session: SessionDep) -> list[LevelOut]:
    levels = await service.list_levels(session, access.workspace_id)
    return [LevelOut.model_validate(level, from_attributes=True) for level in levels]


@workspaces_router.post(
    "/{workspace_id}/levels", status_code=status.HTTP_201_CREATED, responses=responses(409)
)
async def create_level(payload: LevelCreate, access: AsAdmin, session: SessionDep) -> LevelOut:
    level = await service.create_level(
        session, access.workspace_id, name=payload.name, rank=payload.rank, color=payload.color
    )
    await session.commit()
    return LevelOut.model_validate(level, from_attributes=True)


@workspaces_router.patch("/{workspace_id}/levels/{level_id}", responses=responses(409))
async def update_level(
    level_id: uuid.UUID, payload: LevelUpdate, access: AsAdmin, session: SessionDep
) -> LevelOut:
    """Rename or recolor a level. Its rank never changes."""
    level = await service.update_level(
        session, access.workspace_id, level_id, name=payload.name, color=payload.color
    )
    await session.commit()
    return LevelOut.model_validate(level, from_attributes=True)


router = APIRouter()
router.include_router(workspaces_router)
router.include_router(invites.router)
router.include_router(projects.router)

trash_router = APIRouter(tags=["trash"])
InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]


@trash_router.get("/trash")
async def list_tenancy_trash(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[trash.TrashEntry]:
    return await trash.list_trash(session, principal)


@trash_router.get("/trash/{kind}/{target_id}/summary", responses=responses(403, 404, 409))
async def tenancy_trash_summary(
    kind: trash.TrashKind, target_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> trash.TrashSummary:
    return await trash.summary(session, principal, kind, target_id)


@trash_router.post("/trash/{kind}/{target_id}", responses=responses(403, 404, 409))
async def trash_tenancy(
    kind: trash.TrashKind,
    target_id: uuid.UUID,
    payload: trash.TrashConfirmation,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> trash.TrashEntry:
    entry = await trash.move_to_trash(session, principal, kind, target_id, payload)
    await session.commit()
    return entry


@trash_router.post(
    "/trash/{kind}/{target_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def restore_tenancy(
    kind: trash.TrashKind, target_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> None:
    await trash.restore(session, principal, kind, target_id)
    await session.commit()


@trash_router.get("/instance/workspaces/trash")
async def list_server_workspace_trash(
    _: InstanceAdmin, session: SessionDep
) -> list[trash.ServerTrashEntry]:
    return await trash.list_server_trash(session)


@trash_router.post(
    "/instance/workspaces/trash/{workspace_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 409),
)
async def restore_server_workspace(
    workspace_id: uuid.UUID, principal: InstanceAdmin, session: SessionDep
) -> None:
    await trash.restore(session, principal, "workspace", workspace_id, server=True)
    await session.commit()


router.include_router(trash_router)
