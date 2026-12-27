"""What the instance is and offers, plus the operator endpoints of the instance admin."""

import uuid
from datetime import datetime
from importlib.metadata import version
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import agent_guides, domains, events, permissions
from syna.agent_guides import AgentGuideOut, AgentGuideProject, AgentGuideText, AgentGuideUpdate
from syna.auth import service as auth_service
from syna.auth import sso, two_step
from syna.auth.app_access import APP_CONTRACT
from syna.auth.principal import OptionalPrincipalDep, PrincipalDep
from syna.auth.providers import available_providers
from syna.auth.router import reconfirm
from syna.auth.schemas import (
    IdentityProviderCreate,
    IdentityProviderOut,
    IdentityProviderUpdate,
)
from syna.config import get_settings as get_config
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.extensions import registry
from syna.instance import services, setup, users
from syna.instance import settings as instance_settings
from syna.instance.settings import FontPair, InstanceSettings, Palette, RowLayout
from syna.mcp.server import mcp_url
from syna.notifications import channels
from syna.permissions import Principal, require_instance_admin
from syna.workspaces.models import Project, Workspace

router = APIRouter(prefix="/instance", tags=["instance"])

InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]


class AuthProviderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    kind: Literal["password", "redirect"]


class MapsInfo(BaseModel):
    """What draws the maps of databases, or that there are none."""

    tiles_url: str = Field(description="The images, with {z}, {x} and {y} to fill in.")
    attribution: str
    search: bool = Field(description="Whether an address can be looked up.")

    @classmethod
    def configured(cls) -> "MapsInfo | None":
        config = get_config()
        if not config.map_tiles_url.strip():
            return None
        return cls(
            tiles_url=config.map_tiles_url.strip(),
            attribution=config.map_attribution,
            search=bool(config.geocoder_url.strip()),
        )


class InstanceInfo(BaseModel):
    edition: str
    setup_required: bool
    auth_providers: list[AuthProviderOut]
    capabilities: list[str] = Field(description="Features available on this instance.")
    mcp_url: str | None = Field(
        description="Where agents connect to the MCP server; null when it is switched off."
    )
    version: str | None = Field(description="Only for authenticated callers.")
    services: dict[str, bool] | None = Field(
        description="Optional services and whether they are configured. Only when authenticated."
    )
    push_public_key: str | None = Field(
        default=None,
        description="The application server key the browser subscribes to push "
        "notifications with; null while push is not set up.",
    )
    push_relay_url: str | None = Field(
        default=None,
        description="Where the Syna app asks for the address its notifications are sent to; "
        "null while push, or push to the app, is off.",
    )
    palette: Palette = Field(
        description="The colour palette of the interface, also shown before signing in."
    )
    font_pair: FontPair = Field(
        description="The typeface pair of the interface, also shown before signing in."
    )
    page_layout: RowLayout = Field(
        description="Where the pages of database rows show their properties, unless a "
        "workspace, a project, a database or the row says otherwise."
    )
    can_create_workspace: bool | None = Field(
        description=(
            "Whether the caller may create a company workspace, from the `workspace_creation` "
            "setting and the limits of the credential. Only when authenticated."
        )
    )
    ask_agent_mode: bool = Field(
        description="Whether Ask Syna may answer in agent mode: the instance admin can switch "
        "it off (`ask_agent_mode` of the instance settings)."
    )
    upload_max_mb: int | None = Field(
        default=None, description="How large one uploaded file may be. Only when authenticated."
    )
    app_contract: int | None = Field(
        default=None,
        description="What the Syna app must agree on with this server; null while the server "
        "does not accept the app. A server that does not say is older than the app.",
    )
    app_offline: bool = Field(
        default=False,
        description="Whether the Syna app may keep what a person opened, to read it offline.",
    )
    # Null for who is signed out, and on an instance without maps.
    maps: MapsInfo | None = None


class InstanceUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    is_instance_admin: bool
    is_active: bool
    two_step_enabled: bool
    created_at: datetime


class InstanceUserUpdate(BaseModel):
    is_active: bool | None = None
    is_instance_admin: bool | None = None


class AdminConfirmation(BaseModel):
    """The acting admin proves again who they are."""

    password: str | None = Field(
        default=None,
        description="The caller's own password. An account without one needs a sign-in in "
        "the last ten minutes instead.",
    )
    code: str | None = Field(
        default=None,
        description="With two-step verification on for the caller: a code from their "
        "authenticator app or a recovery code. Can be left out within ten minutes of "
        "`POST /auth/two-step/confirm`.",
    )


async def _can_create_workspace(session: AsyncSession, principal: Principal) -> bool:
    try:
        await permissions.ensure_can_create_workspace(session, principal)
    except HTTPException:
        return False
    return True


@router.get("")
async def get_instance(principal: OptionalPrincipalDep, session: SessionDep) -> InstanceInfo:
    """Public. The frontend shows or hides screens from this."""
    authenticated = principal is not None
    settings = await instance_settings.get_settings(session)
    capabilities = {*domains.capabilities(), *registry.capabilities}
    if not settings.mcp_enabled:
        capabilities.discard("mcp")
    if settings.linking == "off":
        capabilities.discard("linked_servers")
    push_keys = await channels.push_keys(session)
    if push_keys:
        capabilities.add("push_notifications")
    return InstanceInfo(
        edition="community",
        setup_required=await setup.setup_required(session),
        auth_providers=[
            AuthProviderOut.model_validate(provider)
            for provider in await available_providers(session)
        ],
        capabilities=sorted(capabilities),
        mcp_url=mcp_url() if settings.mcp_enabled else None,
        version=version("syna") if authenticated else None,
        upload_max_mb=get_config().upload_max_mb if authenticated else None,
        services=services.configured() if authenticated else None,
        push_public_key=push_keys.public if push_keys else None,
        push_relay_url=await channels.app_relay(session),
        palette=settings.palette,
        font_pair=settings.font_pair,
        page_layout=settings.page_layout,
        can_create_workspace=(
            await _can_create_workspace(session, principal) if principal is not None else None
        ),
        ask_agent_mode=settings.ask_agent_mode,
        app_contract=APP_CONTRACT if settings.app_enabled else None,
        app_offline=settings.app_enabled and settings.app_offline_enabled,
        maps=MapsInfo.configured() if authenticated else None,
    )


@router.get("/settings")
async def get_instance_settings(_: InstanceAdmin, session: SessionDep) -> InstanceSettings:
    return await instance_settings.get_settings(session)


@router.patch("/settings")
async def update_instance_settings(
    payload: InstanceSettings, _: InstanceAdmin, session: SessionDep
) -> InstanceSettings:
    """Change the settings present in the body; the others keep their value."""
    changes = payload.model_dump(exclude_unset=True)
    if payload.push_enabled:
        await channels.make_push_keys(session)
    updated = await instance_settings.update_settings(session, changes)
    if changes:
        await events.emit(session, "instance.change_settings", metadata={"changes": changes})
    await session.commit()
    return updated


async def _instance_guide_out(
    session: AsyncSession, guide: agent_guides.InstanceGuide, *, admin: bool
) -> AgentGuideOut:
    edited_by = await agent_guides.editor(session, guide.edited_by) if admin else None
    return agent_guides.guide_out(guide.markdown, guide.edited_at, edited_by)


@router.get("/agent-guide")
async def get_instance_agent_guide(principal: PrincipalDep, session: SessionDep) -> AgentGuideOut:
    """What the instance admins tell every agent: the MCP server sends it after the base
    guide. Anyone signed in reads it; who changed it last is told only to an instance admin
    in a browser session, the one credential that may change it."""
    admin = principal.token_id is None and await permissions.is_instance_admin(session, principal)
    guide = await agent_guides.instance_guide_state(session)
    return await _instance_guide_out(session, guide, admin=admin)


@router.put("/agent-guide", responses=responses(422))
async def update_instance_agent_guide(
    payload: AgentGuideUpdate, principal: InstanceAdmin, session: SessionDep
) -> AgentGuideOut:
    """Replace the guide of the instance; an empty one removes it."""
    markdown = agent_guides.markdown_of(payload)
    guide = await agent_guides.instance_guide_state(session)
    if markdown != guide.markdown:
        guide = await agent_guides.set_instance_guide(session, markdown, principal.user_id)
        await events.emit(
            session, "instance.change_settings", metadata={"changes": {"agent_guide": True}}
        )
    await session.commit()
    return await _instance_guide_out(session, guide, admin=True)


@router.get("/agent-guide/base")
async def get_base_agent_guide(_: PrincipalDep) -> AgentGuideText:
    """The base guide, the same on every instance: agents get it before the guide of the
    instance. It ships with Syna and is not changed here."""
    return agent_guides.text_out(agent_guides.base_guide())


@router.post("/agent-guide/preview", responses=responses(422))
async def preview_agent_guide(payload: AgentGuideUpdate, _: PrincipalDep) -> AgentGuideText:
    """A guide as agents would read it, without keeping it: the Markdown of a draft of the
    editor and its length, or the document of some Markdown. Its length is not checked."""
    return agent_guides.text_out(agent_guides.converted(payload))


@router.get("/agent-guide/projects")
async def list_project_agent_guides(
    principal: InstanceAdmin, session: SessionDep
) -> list[AgentGuideProject]:
    """The projects with a guide of their own, among those the admin reaches."""
    reachable = permissions.access_scope(principal).subquery()
    rows = await session.execute(
        select(
            Project.id,
            Project.name,
            Project.slug,
            Workspace.id,
            Workspace.name,
            Workspace.slug,
            func.length(Project.agent_guide),
            Project.agent_guide_edited_at,
        )
        .join(reachable, reachable.c.project_id == Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.agent_guide != "")
        .distinct()
        .order_by(Workspace.name, Project.name, Project.id)
    )
    return [
        AgentGuideProject(
            project_id=project_id,
            project_name=project_name,
            project_slug=project_slug,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            workspace_slug=workspace_slug,
            length=length,
            edited_at=edited_at,
        )
        for (
            project_id,
            project_name,
            project_slug,
            workspace_id,
            workspace_name,
            workspace_slug,
            length,
            edited_at,
        ) in rows
    ]


@router.get("/users")
async def list_instance_users(
    _: InstanceAdmin,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[InstanceUser]:
    """Every account of the instance, oldest first."""
    rows = await users.list_users(session, limit=limit, offset=offset)
    return [InstanceUser.model_validate(user) for user in rows]


@router.patch("/users/{user_id}", responses=responses(404, 409))
async def update_instance_user(
    user_id: uuid.UUID, payload: InstanceUserUpdate, principal: InstanceAdmin, session: SessionDep
) -> InstanceUser:
    """Deactivate or reactivate an account, grant or revoke the instance admin role.

    Granting the role, or reactivating an account that has it, needs a recent
    second step when the caller has two-step verification on (403
    ``auth.two_step_confirmation_required``: ``POST /auth/two-step/confirm``).
    """
    user = await users.update_user(
        session,
        user_id,
        is_active=payload.is_active,
        is_instance_admin=payload.is_instance_admin,
        actor=principal,
    )
    await session.commit()
    return InstanceUser.model_validate(user)


@router.post(
    "/users/{user_id}/two-step/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404, 422, 429),
)
async def reset_user_two_step(
    user_id: uuid.UUID, payload: AdminConfirmation, principal: InstanceAdmin, session: SessionDep
) -> None:
    """Turn off two-step verification of a locked-out person, who then sets it up again.

    The admin confirms with their own password, and their own code when they
    have two-step verification on (403 ``auth.reconfirmation_required``,
    ``auth.two_step_confirmation_required``). The person's sessions end. An
    admin cannot reset their own (403 ``two_step.reset_own_account``): they turn
    it off from their account with their password and a code, or, locked out,
    with ``syna admin reset-two-step``. Nothing is revealed: no secret, no
    recovery code. Recorded in the audit log.

    The two-step verification of an instance admin is reset only by an admin who
    has it on too (403 ``two_step.reset_admin_needs_two_step``): a password alone
    never removes an admin's second factor. ``syna admin reset-two-step`` stays
    the way back for an instance whose other admins do not use it.
    """
    if user_id == principal.user_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "two_step.reset_own_account",
            "Turn off your own two-step verification from your account, with your password "
            "and a code",
        )
    await reconfirm(
        session,
        principal,
        password=payload.password,
        code=payload.code,
        action="user.reset_two_step",
    )
    user = await two_step.lock_user(session, user_id)
    if user is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "user.not_found", "User not found")
    if user.is_instance_admin and not await two_step.is_enabled(session, principal.user_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "two_step.reset_admin_needs_two_step",
            "Only an admin who uses two-step verification can turn off another admin's",
        )
    if user.two_step_enabled or user.totp_secret is not None:
        ended = await auth_service.end_sessions(session, user.id)
        await two_step.reset(session, user, ended_sessions=ended)
    await session.commit()


# --- Identity providers -----------------------------------------------------


@router.get("/identity-providers")
async def list_identity_providers(
    _: InstanceAdmin, session: SessionDep
) -> list[IdentityProviderOut]:
    return [sso.provider_out(provider) for provider in await sso.list_providers(session)]


@router.post("/identity-providers", status_code=status.HTTP_201_CREATED)
async def create_identity_provider(
    payload: IdentityProviderCreate, principal: InstanceAdmin, session: SessionDep
) -> IdentityProviderOut:
    """Add an OpenID Connect provider. Register its ``redirect_uri`` at the provider.

    A provider can sign people in: with two-step verification on, the admin must
    have confirmed a second step recently (``POST /auth/two-step/confirm``).
    """
    await two_step.ensure_recently_confirmed(session, principal)
    provider = await sso.create_provider(session, payload)
    await session.commit()
    return sso.provider_out(provider)


@router.patch("/identity-providers/{provider_id}", responses=responses(404))
async def update_identity_provider(
    provider_id: uuid.UUID,
    payload: IdentityProviderUpdate,
    principal: InstanceAdmin,
    session: SessionDep,
) -> IdentityProviderOut:
    """Change the fields present in the body. A new ``client_secret`` replaces the stored one.

    Needs a recent second step, like creating a provider.
    """
    await two_step.ensure_recently_confirmed(session, principal)
    provider = await sso.update_provider(session, provider_id, payload)
    await session.commit()
    return sso.provider_out(provider)


@router.delete(
    "/identity-providers/{provider_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(404),
)
async def delete_identity_provider(
    provider_id: uuid.UUID, _: InstanceAdmin, session: SessionDep
) -> None:
    """Remove a provider. Accounts stay, and keep their sessions."""
    await sso.delete_provider(session, provider_id)
    await session.commit()
