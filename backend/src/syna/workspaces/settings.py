"""Workspace settings: the typed view of ``workspaces.settings``.

A module that needs a workspace setting adds a field with its default to
:class:`WorkspaceSettings`, and its validation to :func:`update_settings` when
the value must be checked against the workspace. No migration is needed.
"""

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.permissions import UNLIMITED_CLEARANCE, WorkspaceAccess
from syna.workspaces import service
from syna.workspaces.models import Workspace


class WorkspaceSettings(BaseModel):
    external_processing_max_rank: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Highest confidentiality level that may be sent to an external model provider. "
            "Null: no ceiling."
        ),
    )


def get_settings(workspace: Workspace) -> WorkspaceSettings:
    return WorkspaceSettings.model_validate(workspace.settings)


async def update_settings(
    session: AsyncSession, actor: WorkspaceAccess, workspace: Workspace, patch: WorkspaceSettings
) -> WorkspaceSettings:
    """Apply the fields set in ``patch``; the others keep their value."""
    current = get_settings(workspace)
    changes = {
        name: {"from": getattr(current, name), "to": value}
        for name, value in patch.model_dump(exclude_unset=True).items()
        if value != getattr(current, name)
    }
    if not changes:
        return current
    if "external_processing_max_rank" in changes:
        rank = patch.external_processing_max_rank
        if rank is not None:
            await service.ensure_level_exists(session, workspace.id, rank)
        # Raising the ceiling exposes content up to it: the usual limit applies.
        permissions.ensure_can_assign_level(actor, UNLIMITED_CLEARANCE if rank is None else rank)
    updated = current.model_copy(update={name: change["to"] for name, change in changes.items()})
    workspace.settings = updated.model_dump()
    await session.flush()
    await events.emit(
        session,
        "workspace.change_settings",
        workspace_id=workspace.id,
        target_type="workspace",
        target_id=workspace.id,
        metadata={"changes": changes},
    )
    return updated
