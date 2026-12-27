"""Model slots of a workspace: overrides of the instance defaults, with encrypted keys.

The provider, model and base URL of an override live in the typed workspace
settings (``WorkspaceSettings.models``); its API key lives encrypted in
``llm_api_keys`` and is never returned. A key goes with an endpoint: changing
the provider or the base URL of a slot drops the stored key unless a new one is
given, so a key cannot be redirected to another server. An override without a
key of its own uses the instance key, only for the instance's own endpoint.
"""

import uuid
from typing import Literal

from fastapi import status
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, events, net
from syna.errors import ApiError
from syna.llm import config
from syna.llm.models import LlmApiKey
from syna.llm.types import SLOTS, ModelConfig, NotConfigured, ProviderName, Slot
from syna.workspaces import service as workspaces
from syna.workspaces.models import Workspace
from syna.workspaces.settings import ModelOverride, WorkspaceSettings, get_settings


class ModelSlotUpdate(BaseModel):
    provider: ProviderName
    model: str = Field(min_length=1, max_length=128)
    base_url: str | None = Field(
        default=None,
        max_length=500,
        description="An https URL on a public address, unless the operator allows the host "
        "(SYNA_LLM_ALLOWED_HOSTS), which may then use http too. Null: the provider's public "
        "endpoint.",
    )
    api_key: SecretStr | None = Field(
        default=None,
        min_length=1,
        description="Write-only. Omitted: keep the stored key when the endpoint is unchanged.",
    )
    tools: bool = Field(
        default=False,
        description="The OpenAI-compatible model accepts tools (function calling), which agent "
        "mode needs. Anthropic models always do.",
    )

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value


class ModelChoice(BaseModel):
    """A model this workspace or this server already sends texts to."""

    provider: ProviderName
    model: str
    base_url: str | None
    tools: bool


class ModelSlotOut(BaseModel):
    slot: Slot
    configured: bool
    source: Literal["workspace", "instance"] | None
    provider: ProviderName | None
    model: str | None
    base_url: str | None
    has_workspace_key: bool = Field(description="An encrypted key is stored for this workspace.")
    tools: bool = Field(description="The model accepts tools: agent mode is available.")
    choices: list[ModelChoice] = Field(
        description="The models already approved that the slot can use as it is, without another "
        "key: those who looks after AI chooses from."
    )


def supports_tools(config: ModelConfig | ModelOverride) -> bool:
    """Whether the model accepts tool definitions.

    Anthropic models do; an OpenAI-compatible one when its configuration says so
    (``SYNA_LLM_TOOLS`` for the instance default, ``tools`` for a workspace slot).
    A provider may still refuse them at run time with ``ToolsUnsupported``.
    """
    return config.provider == "anthropic" or config.tools


async def _stored_key(session: AsyncSession, workspace_id: uuid.UUID, slot: Slot) -> str | None:
    ciphertext = await session.scalar(
        select(LlmApiKey.ciphertext).where(
            LlmApiKey.workspace_id == workspace_id, LlmApiKey.slot == slot
        )
    )
    return crypto.decrypt(ciphertext) if ciphertext else None


def _base_url(provider: ProviderName, base_url: str | None) -> str | None:
    return base_url or config.default_base_url(provider)


async def resolve(session: AsyncSession, workspace: Workspace | None, slot: Slot) -> ModelConfig:
    """The effective configuration of a slot; raises :class:`NotConfigured`."""
    instance = config.instance_config(slot)
    override = get_settings(workspace).models.get(slot) if workspace is not None else None
    if override is None:
        if instance is None:
            raise NotConfigured(slot)
        return instance
    base_url = _base_url(override.provider, override.base_url)
    key = await _stored_key(session, workspace.id, slot)
    if key is None and instance is not None:
        same_endpoint = (
            instance.provider == override.provider
            and _base_url(instance.provider, instance.base_url) == base_url
        )
        key = instance.api_key if same_endpoint else None
    if key is None:
        raise NotConfigured(slot, f"The {slot} model of this workspace has no API key")
    return ModelConfig(
        override.provider, override.model, base_url, key, "workspace", override.tools
    )


def _choice(model: ModelConfig | ModelOverride | ModelSlotUpdate) -> ModelChoice:
    return ModelChoice(
        provider=model.provider,
        model=model.model,
        base_url=_base_url(model.provider, model.base_url),
        tools=supports_tools(model),
    )


def _choices(workspace: Workspace, slot: Slot, *, has_key: bool) -> list[ModelChoice]:
    """Approved by who chose them: the operator for the server, the admins for the workspace.
    With a key of its own the slot stays where the key is for; without, on the server's."""
    models = get_settings(workspace).models
    current = models.get(slot)
    default = config.instance_config(slot)
    place = current if has_key else default
    if place is None:
        return []
    known = [
        _choice(model)
        for other in SLOTS
        if (other == "embedding") == (slot == "embedding")
        for model in (models.get(other), config.instance_config(other))
        if model is not None
    ]
    at = _choice(place)
    return [
        choice
        for index, choice in enumerate(known)
        if (choice.provider, choice.base_url) == (at.provider, at.base_url)
        and choice not in known[:index]
    ]


async def ensure_approved(
    session: AsyncSession, workspace_id: uuid.UUID, slot: Slot, payload: ModelSlotUpdate | None
) -> None:
    """What who looks after AI may choose: no new address, model or key, and no key deleted.
    ``payload`` None: back to the default of the server."""
    workspace = await workspaces.get_workspace(session, workspace_id)
    has_key = await _stored_key(session, workspace_id, slot) is not None
    if payload is None:
        approved = not has_key
    else:
        approved = payload.api_key is None and _choice(payload) in _choices(
            workspace, slot, has_key=has_key
        )
    if not approved:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "models.not_approved",
            "Only an admin adds a model, an address or a key",
        )


async def describe(session: AsyncSession, workspace: Workspace) -> list[ModelSlotOut]:
    stored = set(
        await session.scalars(select(LlmApiKey.slot).where(LlmApiKey.workspace_id == workspace.id))
    )
    slots = []
    for slot in SLOTS:
        try:
            effective: ModelConfig | None = await resolve(session, workspace, slot)
        except NotConfigured:
            effective = None
        override = get_settings(workspace).models.get(slot)
        shown = override or effective
        slots.append(
            ModelSlotOut(
                slot=slot,
                configured=effective is not None,
                source="workspace" if override else effective.source if effective else None,
                provider=shown.provider if shown else None,
                model=shown.model if shown else None,
                base_url=_base_url(shown.provider, shown.base_url) if shown else None,
                has_workspace_key=slot in stored,
                tools=slot != "embedding" and shown is not None and supports_tools(shown),
                choices=_choices(workspace, slot, has_key=slot in stored),
            )
        )
    return slots


def _save(workspace: Workspace, models: dict[Slot, ModelOverride]) -> None:
    current = get_settings(workspace)
    workspace.settings = WorkspaceSettings.model_validate(
        {**current.model_dump(), "models": models}
    ).model_dump(mode="json")


async def update_slot(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    slot: Slot,
    payload: ModelSlotUpdate,
    *,
    approved: bool = False,
) -> Workspace:
    """``approved``: only to what :func:`ensure_approved` lets, as the settings are now."""
    if slot == "embedding" and payload.provider != "openai_compatible":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "models.embedding_provider",
            "Embeddings come from an OpenAI-compatible provider",
        )
    if payload.base_url is not None:
        # Workspace admins must not point the server at its own network.
        try:
            await net.check_destination(payload.base_url, allow=config.endpoint_allowlist())
        except net.BlockedDestination as exc:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "models.endpoint_blocked", str(exc)
            ) from None
    workspace = await workspaces.get_workspace(session, workspace_id, lock=True)
    if approved:
        await ensure_approved(session, workspace_id, slot, payload)
    models = dict(get_settings(workspace).models)
    previous = models.get(slot)
    override = ModelOverride(
        provider=payload.provider,
        model=payload.model,
        base_url=payload.base_url,
        tools=payload.tools,
    )
    stored = await session.scalar(
        select(LlmApiKey).where(LlmApiKey.workspace_id == workspace_id, LlmApiKey.slot == slot)
    )
    endpoint_changed = previous is None or (previous.provider, previous.base_url) != (
        override.provider,
        override.base_url,
    )
    if payload.api_key is not None:
        ciphertext = crypto.encrypt(payload.api_key.get_secret_value())
        # An upsert: a concurrent request may store a key for the slot meanwhile.
        upsert = insert(LlmApiKey).values(
            workspace_id=workspace_id, slot=slot, ciphertext=ciphertext
        )
        await session.execute(
            upsert.on_conflict_do_update(
                index_elements=[LlmApiKey.workspace_id, LlmApiKey.slot],
                set_={"ciphertext": upsert.excluded.ciphertext, "updated_at": func.now()},
            )
        )
        key_change = "replaced" if stored else "set"
    elif stored is not None and endpoint_changed:
        await session.delete(stored)
        key_change = "removed"
    else:
        key_change = "kept" if stored else "none"
    models[slot] = override
    _save(workspace, models)
    await session.flush()
    await events.emit(
        session,
        "workspace.change_models",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={
            "slot": slot,
            "from": previous.model_dump() if previous else None,
            "to": override.model_dump(),
            "api_key": key_change,
        },
    )
    return workspace


async def reset_slot(
    session: AsyncSession, workspace_id: uuid.UUID, slot: Slot, *, approved: bool = False
) -> Workspace:
    """Back to the instance default; the stored key is deleted."""
    workspace = await workspaces.get_workspace(session, workspace_id, lock=True)
    if approved:
        await ensure_approved(session, workspace_id, slot, None)
    models = dict(get_settings(workspace).models)
    previous = models.pop(slot, None)
    removed = await session.execute(
        delete(LlmApiKey).where(LlmApiKey.workspace_id == workspace_id, LlmApiKey.slot == slot)
    )
    if previous is None and not removed.rowcount:
        return workspace
    _save(workspace, models)
    await session.flush()
    await events.emit(
        session,
        "workspace.change_models",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={
            "slot": slot,
            "from": previous.model_dump() if previous else None,
            "to": None,
            "api_key": "removed" if removed.rowcount else "none",
        },
    )
    return workspace
