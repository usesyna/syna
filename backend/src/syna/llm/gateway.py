"""The gateway: every completion and embedding call of Syna goes through here."""

import dataclasses
import math
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import anyio

from syna.db import SessionLocal
from syna.llm import config, middleware, providers
from syna.llm.providers import CompletionRequest, ToolInput
from syna.llm.settings import resolve
from syna.llm.types import (
    Completion,
    Embeddings,
    LlmCall,
    Message,
    ModelConfig,
    NotConfigured,
    Operation,
    Slot,
    ToolChoice,
    ToolDefinition,
    Usage,
)
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings


async def _call(
    operation: Operation,
    slot: Slot,
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    model_config: ModelConfig | None = None,
) -> tuple[LlmCall, ModelConfig]:
    """``model_config``: use this instead of what the slot resolves to."""
    async with SessionLocal() as session:
        workspace = await session.get(Workspace, workspace_id) if workspace_id else None
        if workspace_id is not None and workspace is None:
            raise ValueError(f"Unknown workspace {workspace_id}")
        if model_config is None:
            model_config = await resolve(session, workspace, slot)
    call = LlmCall(
        operation=operation,
        slot=slot,
        feature=feature,
        workspace_id=workspace_id,
        user_id=user_id,
        max_level_rank=max_level_rank,
        provider=model_config.provider,
        model=model_config.model,
        ceiling_rank=(get_settings(workspace).external_processing_max_rank if workspace else None),
    )
    return call, model_config


async def _prepare(
    operation: Operation,
    slot: Slot,
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    model_config: ModelConfig | None = None,
) -> tuple[LlmCall, ModelConfig]:
    call, model_config = await _call(
        operation,
        slot,
        feature=feature,
        max_level_rank=max_level_rank,
        workspace_id=workspace_id,
        user_id=user_id,
        model_config=model_config,
    )
    for item in middleware.chain():
        await item.before(call)
    return call, model_config


async def _finish(call: LlmCall, usage: Usage) -> None:
    for item in reversed(middleware.chain()):
        await item.after(call, usage)


async def transcribe(
    data: bytes,
    file_name: str,
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> str:
    """The words of a recording, from the model of ``SYNA_TRANSCRIPTION_MODEL``."""
    model_config = config.transcription_config()
    if model_config is None:
        raise NotConfigured("embedding", "No model is configured to write out recordings")
    call, model_config = await _call(
        "transcription",
        "embedding",
        feature=feature,
        max_level_rank=max_level_rank,
        workspace_id=workspace_id,
        user_id=user_id,
        model_config=model_config,
    )
    for item in middleware.chain():
        await item.before(call)
    text, tokens = await providers.transcribe(model_config, data, file_name)
    await _finish(call, Usage(model_config.model, *tokens))
    return text


async def complete(
    messages: list[Message],
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    slot: Slot = "chat",
    system: str | None = None,
    max_tokens: int | None = None,
    json_schema: dict[str, Any] | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: ToolChoice | None = None,
    model_config: ModelConfig | None = None,
) -> Completion:
    """``model_config``: the model the slot was resolved to before, when its cost was counted."""
    call, model_config = await _prepare(
        "completion",
        slot,
        feature=feature,
        max_level_rank=max_level_rank,
        workspace_id=workspace_id,
        user_id=user_id,
        model_config=model_config,
    )
    completion = await providers.complete(
        model_config,
        CompletionRequest(messages, system, max_tokens, json_schema, tools, tool_choice),
    )
    await _finish(call, _usage(completion))
    return completion


def _usage(completion: Completion) -> Usage:
    return Usage(
        completion.model,
        completion.input_tokens,
        completion.output_tokens,
        cache_read=completion.cache_read,
        cache_written=completion.cache_written,
    )


class CompletionStream:
    """Async iterator of text deltas; :attr:`completion` is set once it is exhausted."""

    def __init__(self, events: AsyncGenerator[str | Completion]) -> None:
        self._events = events
        self.completion: Completion | None = None

    def __aiter__(self) -> "CompletionStream":
        return self

    async def __anext__(self) -> str:
        while True:
            event = await anext(self._events)
            if isinstance(event, Completion):
                self.completion = event
                continue
            return event

    async def aclose(self) -> None:
        await self._events.aclose()


# Characters per token when the provider gave no count: fewer than usual, so that an
# estimate errs on the side of the cost.
_CHARACTERS_PER_TOKEN = 3


def _estimate(model: str, request: CompletionRequest, output: str) -> Usage:
    """The usage of a stream that ended without the provider's count."""
    sent = sum(len(message.text()) for message in request.messages) + len(request.system or "")
    return Usage(
        model,
        math.ceil(sent / _CHARACTERS_PER_TOKEN),
        math.ceil(len(output) / _CHARACTERS_PER_TOKEN),
    )


async def _record(call: LlmCall, usage: Usage) -> None:
    # Shielded: the cancellation of the reader must not cancel the ledger too.
    with anyio.CancelScope(shield=True):
        await _finish(call, usage)


async def _stream_events(
    call: LlmCall, model_config: ModelConfig, request: CompletionRequest
) -> AsyncGenerator[str | Completion]:
    """The provider's events; the usage is recorded once, however the stream ends.

    A stream that fails midway, or that its reader stops (a client that went
    away, a cancelled task), is recorded with an estimate of what was sent and
    received, the arguments of tool calls included; a refusal before anything
    came back is not.
    """
    parts: list[str] = []
    tool_input: list[str] = []
    recorded, cancelled = False, False
    try:
        async for event in providers.stream(model_config, request):
            if isinstance(event, Completion):
                completion = dataclasses.replace(event, text="".join(parts))
                recorded = True
                await _record(call, _usage(event))
                yield completion
            elif isinstance(event, ToolInput):
                tool_input.append(event.fragment)
            else:
                parts.append(event)
                yield event
    except (GeneratorExit, anyio.get_cancelled_exc_class()):
        cancelled = True
        raise
    finally:
        if not recorded and (parts or tool_input or cancelled):
            recorded = True
            output = "".join(parts) + "".join(tool_input)
            await _record(call, _estimate(model_config.model, request, output))


async def stream(
    messages: list[Message],
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    slot: Slot = "chat",
    system: str | None = None,
    max_tokens: int | None = None,
    tools: list[ToolDefinition] | None = None,
    tool_choice: ToolChoice | None = None,
    model_config: ModelConfig | None = None,
) -> CompletionStream:
    """Check the call (configuration, ceiling, middlewares) now, then stream the answer.
    ``model_config`` as in :func:`complete`."""
    call, model_config = await _prepare(
        "completion",
        slot,
        feature=feature,
        max_level_rank=max_level_rank,
        workspace_id=workspace_id,
        user_id=user_id,
        model_config=model_config,
    )
    request = CompletionRequest(messages, system, max_tokens, tools=tools, tool_choice=tool_choice)
    return CompletionStream(_stream_events(call, model_config, request))


async def record_tool_call(
    tool: str,
    *,
    feature: str,
    workspace_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    slot: Slot = "chat",
) -> None:
    """Record a tool the model of ``slot`` had run: a ledger row without tokens.

    The row goes through the ``after`` hooks of the middlewares like a model
    call, with the operation ``tool`` and the tool's name as the model; nothing
    is sent to a provider, so the ``before`` hooks do not run.
    """
    call, _ = await _call(
        "tool",
        slot,
        feature=feature,
        max_level_rank=0,
        workspace_id=workspace_id,
        user_id=user_id,
    )
    await _record(call, Usage(tool, 0, 0))


async def embed(
    texts: list[str],
    *,
    feature: str,
    max_level_rank: int,
    workspace_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> Embeddings:
    dimensions = config.embedding_dimensions()
    call, model_config = await _prepare(
        "embedding",
        "embedding",
        feature=feature,
        max_level_rank=max_level_rank,
        workspace_id=workspace_id,
        user_id=user_id,
    )
    if not texts:
        return Embeddings([], model_config.model, dimensions, 0)
    vectors, tokens = await providers.embed(model_config, texts, dimensions)
    await _finish(call, Usage(model_config.model, tokens, 0))
    return Embeddings(vectors, model_config.model, dimensions, tokens)
