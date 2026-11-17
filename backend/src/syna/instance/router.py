"""What the instance is and offers, plus the operator endpoints of the instance admin."""

import uuid
from datetime import datetime
from importlib.metadata import version
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from syna import domains, events, permissions
from syna.auth.principal import OptionalPrincipalDep
from syna.auth.providers import providers
from syna.db import SessionDep
from syna.errors import responses
from syna.extensions import registry
from syna.instance import services, setup, users
from syna.instance import settings as instance_settings
from syna.instance.settings import InstanceSettings
from syna.mcp.server import mcp_url
from syna.permissions import Principal, require_instance_admin

router = APIRouter(prefix="/instance", tags=["instance"])

InstanceAdmin = Annotated[Principal, Depends(require_instance_admin)]


class AuthProviderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    kind: Literal["password", "redirect"]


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
    can_create_workspace: bool | None = Field(
        description=(
            "Whether the caller may create a company workspace, from the `workspace_creation` "
            "setting and the limits of the credential. Only when authenticated."
        )
    )


class InstanceUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    is_instance_admin: bool
    is_active: bool
    created_at: datetime


class InstanceUserUpdate(BaseModel):
    is_active: bool | None = None
    is_instance_admin: bool | None = None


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
    return InstanceInfo(
        edition="community",
        setup_required=await setup.setup_required(session),
        auth_providers=[AuthProviderOut.model_validate(provider) for provider in providers()],
        capabilities=sorted(capabilities),
        mcp_url=mcp_url() if settings.mcp_enabled else None,
        version=version("syna") if authenticated else None,
        services=services.configured() if authenticated else None,
        can_create_workspace=(
            await _can_create_workspace(session, principal) if principal is not None else None
        ),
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
    updated = await instance_settings.update_settings(session, changes)
    if changes:
        await events.emit(session, "instance.change_settings", metadata={"changes": changes})
    await session.commit()
    return updated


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
    user_id: uuid.UUID, payload: InstanceUserUpdate, _: InstanceAdmin, session: SessionDep
) -> InstanceUser:
    """Deactivate or reactivate an account, grant or revoke the instance admin role."""
    user = await users.update_user(
        session,
        user_id,
        is_active=payload.is_active,
        is_instance_admin=payload.is_instance_admin,
    )
    await session.commit()
    return InstanceUser.model_validate(user)
