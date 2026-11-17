"""Workspace settings: the typed view of ``workspaces.settings``.

A module that needs a workspace setting adds a field with its default to
:class:`WorkspaceSettings`, and its validation to :func:`update_settings` when
the value must be checked against the workspace. No migration is needed.
"""

from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.errors import ApiError
from syna.permissions import UNLIMITED_CLEARANCE, WorkspaceAccess
from syna.workspaces import service
from syna.workspaces.models import Workspace, WorkspaceKind


class ModelOverride(BaseModel):
    """A model slot configured for this workspace instead of the instance default.

    Its API key is not part of the settings: ``syna.llm`` stores it encrypted.
    """

    provider: Literal["anthropic", "openai_compatible"]
    model: str = Field(min_length=1, max_length=128)
    base_url: str | None = Field(default=None, max_length=500)


class WorkspaceSettings(BaseModel):
    external_processing_max_rank: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Highest confidentiality level that may be sent to an external model provider. "
            "Null: no ceiling."
        ),
    )
    require_two_step: bool = Field(
        default=False,
        description=(
            "Members reach the workspace only with two-step verification on, or signed in "
            "through single sign-on. Turning it on requires the caller to satisfy it."
        ),
    )
    time_zone: str = Field(
        default="UTC",
        max_length=64,
        description="IANA time zone of the workspace (`Europe/Rome`), used by scheduled rules.",
    )
    models: dict[Literal["chat", "fast", "embedding"], ModelOverride] = Field(
        default_factory=dict,
        description=(
            "Model slots configured for this workspace. Read-only here: they are changed "
            "through /workspaces/{workspace_id}/models, which also manages their keys."
        ),
    )
    public_links: Literal["off", "admins", "editors"] = Field(
        default="off",
        description=(
            "Who may publish a page with a public link: nobody, admins, or editors and above. "
            "Defaults to off in company workspaces and to editors in personal ones. Turning it "
            "off suspends every link of the workspace."
        ),
    )
    public_links_show_workspace: bool = Field(
        default=False, description="Whether public pages show the name of the workspace."
    )
    index_direct_messages: bool = Field(
        default=True,
        description=(
            "Whether direct and group conversations are mirrored into the memory, where only "
            "their participants find them. Turning it off removes what was mirrored."
        ),
    )

    @field_validator("time_zone")
    @classmethod
    def _known_time_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone") from None
        return value


def get_settings(workspace: Workspace) -> WorkspaceSettings:
    defaults = {"public_links": "editors" if workspace.kind is WorkspaceKind.PERSONAL else "off"}
    return WorkspaceSettings.model_validate({**defaults, **workspace.settings})


_PUBLIC_LINKS_ORDER = ("off", "admins", "editors")


def widens(current: WorkspaceSettings, patch: WorkspaceSettings) -> bool:
    """Whether ``patch`` lets more people publish, shows more on public pages or sends more
    content to model providers."""
    fields = patch.model_fields_set
    if "public_links" in fields and _PUBLIC_LINKS_ORDER.index(
        patch.public_links
    ) > _PUBLIC_LINKS_ORDER.index(current.public_links):
        return True
    if "external_processing_max_rank" in fields:
        before, after = current.external_processing_max_rank, patch.external_processing_max_rank
        if before is not None and (after is None or after > before):
            return True
    if "public_links_show_workspace" in fields:
        return patch.public_links_show_workspace and not current.public_links_show_workspace
    return False


async def update_settings(
    session: AsyncSession, actor: WorkspaceAccess, workspace: Workspace, patch: WorkspaceSettings
) -> WorkspaceSettings:
    """Apply the fields set in ``patch``; the others keep their value."""
    if "models" in patch.model_fields_set:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.models_read_only",
            "Model settings are changed through /workspaces/{workspace_id}/models",
        )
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
