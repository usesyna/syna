"""Provider adapters: the only module of Syna that imports a model provider SDK.

Each call opens a client for the configuration it is given and closes it at
the end, so a key changed by an administrator applies to the next call.
Clients never follow redirects, and the endpoint of a workspace is reached
only at the addresses ``syna.net`` allows.
"""

import dataclasses
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2
import openai

from syna import net
from syna.llm import config as llm_config
from syna.llm.types import (
    Completion,
    ContentBlock,
    Message,
    ModelConfig,
    ProviderError,
    StopReason,
    TextBlock,
    ToolChoice,
    ToolDefinition,
    ToolResult,
    ToolsUnsupported,
    ToolUse,
)

# Tests replace the HTTP transport of both SDKs to answer without a network.
transport: Any = None

# Requests declined by a model's safety classifiers are rerun on the fallback
# Anthropic recommends; on models without fallbacks the option is ignored.
ANTHROPIC_BETAS = ["server-side-fallback-2026-07-01"]
DEFAULT_MAX_TOKENS = 16_000
DEFAULT_STREAM_MAX_TOKENS = 64_000
EMBEDDING_BATCH_SIZE = 128
SDK_RETRIES = 2


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    messages: list[Message]
    system: str | None = None
    max_tokens: int | None = None
    json_schema: dict[str, Any] | None = None
    tools: list[ToolDefinition] | None = None
    tool_choice: ToolChoice | None = None


@dataclass(frozen=True, slots=True)
class ToolInput:
    """A fragment of the arguments of a tool call while a stream runs: output of the model
    that is not text for the reader, counted when the stream ends without the provider's
    numbers."""

    fragment: str


# How model servers refuse tools ("does not support tools", "tools are not supported",
# "requires --enable-auto-tool-choice", "requires --jinja").
_TOOLS_WORD = re.compile(r"\b(tools?|tool_choice|function[ _]?call(ing|s)?)\b", re.IGNORECASE)
_UNSUPPORTED = re.compile(r"not support|n't support|unsupported|requires? --", re.IGNORECASE)


def _error(exc: Exception, request: CompletionRequest | None = None) -> ProviderError:
    if isinstance(exc.__cause__, net.BlockedDestination):
        return ProviderError(str(exc.__cause__), retryable=False)
    if isinstance(exc, anthropic.APIConnectionError | openai.APIConnectionError):
        return ProviderError("The provider cannot be reached", retryable=True)
    status = getattr(exc, "status_code", None)
    detail = getattr(exc, "message", None) or str(exc)
    if (
        request is not None
        and request.tools
        and status in (400, 404, 422, 501)
        and _TOOLS_WORD.search(detail)
        and _UNSUPPORTED.search(detail)
    ):
        return ToolsUnsupported(status_code=status)
    known = {
        401: "The provider rejected the API key",
        403: "The API key is not allowed to use this model",
        404: "The model or the endpoint does not exist",
        429: "The provider is limiting the rate of requests",
    }
    message = known.get(status) or f"The provider returned an error ({status}): {detail}"
    return ProviderError(
        message, status_code=status, retryable=status == 429 or (status or 0) >= 500
    )


_SDK_ERRORS = (anthropic.APIError, openai.APIError)


def _parse_json(completion: Completion, schema: dict[str, Any] | None) -> Completion:
    if schema is None or completion.stop_reason != "end":
        return completion
    try:
        data = json.loads(completion.text)
    except json.JSONDecodeError as exc:
        raise ProviderError("The model did not return valid JSON", retryable=True) from exc
    return dataclasses.replace(completion, data=data)


def _http_client(sdk: Any, config: ModelConfig) -> Any:
    """The HTTP client of an SDK: no redirects, and the guard on a workspace's endpoint."""
    options: dict[str, Any] = {"follow_redirects": False}
    if config.source == "workspace":
        allow = llm_config.endpoint_allowlist()
        if config.base_url is not None:
            try:
                net.check_url(config.base_url, allow=allow)
            except net.BlockedDestination as exc:
                raise ProviderError(str(exc), retryable=False) from None
        guarded = transport or net.guarded_transport(allow, http=httpx2)
        options.update(transport=guarded, trust_env=False)
    elif transport is not None:
        options["transport"] = transport
    return sdk.DefaultAsyncHttpxClient(**options)


# --- Anthropic --------------------------------------------------------------

_ANTHROPIC_STOP: dict[str | None, StopReason] = {
    "end_turn": "end",
    "stop_sequence": "end",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
    "tool_use": "tool_use",
}


def _anthropic(config: ModelConfig) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(
        api_key=config.api_key,
        base_url=config.base_url,
        max_retries=SDK_RETRIES,
        http_client=_http_client(anthropic, config),
    )


def _anthropic_block(block: ContentBlock) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {"type": "text", "text": block.text}
    if isinstance(block, ToolUse):
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return {
        "type": "tool_result",
        "tool_use_id": block.tool_use_id,
        "content": block.content,
        "is_error": block.is_error,
    }


def _anthropic_message(message: Message) -> dict[str, Any]:
    content = message.content
    if not isinstance(content, str):
        content = [_anthropic_block(block) for block in content]
    return {"role": message.role, "content": content}


def _anthropic_params(
    config: ModelConfig, request: CompletionRequest, max_tokens: int
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": config.model,
        "max_tokens": request.max_tokens or max_tokens,
        "messages": [_anthropic_message(m) for m in request.messages],
        "betas": ANTHROPIC_BETAS,
        "fallbacks": "default",
    }
    if request.system:
        params["system"] = request.system
    if request.json_schema is not None:
        params["output_config"] = {"format": {"type": "json_schema", "schema": request.json_schema}}
    if request.tools:
        params["tools"] = [
            {"name": tool.name, "description": tool.description, "input_schema": tool.input_schema}
            for tool in request.tools
        ]
        if request.tool_choice:
            params["tool_choice"] = {"type": request.tool_choice}
        # A loop of tools sends all it read again at each step: the cache makes that cheap.
        # Only at Anthropic itself, as other servers may refuse the field.
        if config.base_url is None:
            params["cache_control"] = {"type": "ephemeral"}
    return params


def _anthropic_completion(message: Any) -> Completion:
    usage = message.usage
    cache_written = usage.cache_creation_input_tokens or 0
    cache_read = usage.cache_read_input_tokens or 0
    return Completion(
        text="".join(block.text for block in message.content if block.type == "text"),
        model=message.model,
        input_tokens=usage.input_tokens + cache_written + cache_read,
        output_tokens=usage.output_tokens,
        cache_read=cache_read,
        cache_written=cache_written,
        stop_reason=_ANTHROPIC_STOP.get(message.stop_reason, "other"),
        tool_calls=tuple(
            ToolUse(block.id, block.name, block.input)
            for block in message.content
            if block.type == "tool_use"
        ),
    )


# --- OpenAI-compatible ------------------------------------------------------

_OPENAI_STOP: dict[str | None, StopReason] = {
    "stop": "end",
    "length": "max_tokens",
    "content_filter": "refusal",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
}
_OPENAI_TOOL_CHOICE: dict[ToolChoice, str] = {"auto": "auto", "any": "required", "none": "none"}


def _openai(config: ModelConfig) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        max_retries=SDK_RETRIES,
        http_client=_http_client(openai, config),
    )


def _openai_messages(message: Message) -> list[dict[str, Any]]:
    """A message in the chat format: tool results become messages of the ``tool`` role."""
    if isinstance(message.content, str):
        return [{"role": message.role, "content": message.content}]
    text = "\n\n".join(block.text for block in message.content if isinstance(block, TextBlock))
    if message.role == "assistant":
        calls = [
            {
                "id": block.id,
                "type": "function",
                "function": {"name": block.name, "arguments": json.dumps(block.input)},
            }
            for block in message.content
            if isinstance(block, ToolUse)
        ]
        if not calls:
            return [{"role": "assistant", "content": text}]
        return [{"role": "assistant", "content": text or None, "tool_calls": calls}]
    # The results answer the calls of the previous message, so they come first.
    messages: list[dict[str, Any]] = [
        {
            "role": "tool",
            "tool_call_id": block.tool_use_id,
            # The chat format has no error flag.
            "content": f"Error: {block.content}" if block.is_error else block.content,
        }
        for block in message.content
        if isinstance(block, ToolResult)
    ]
    if text or not messages:
        messages.append({"role": "user", "content": text})
    return messages


def _openai_params(config: ModelConfig, request: CompletionRequest) -> dict[str, Any]:
    messages = [{"role": "system", "content": request.system}] if request.system else []
    for message in request.messages:
        messages += _openai_messages(message)
    params: dict[str, Any] = {"model": config.model, "messages": messages}
    if request.max_tokens:
        params["max_completion_tokens"] = request.max_tokens
    if request.json_schema is not None:
        params["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "output", "schema": request.json_schema, "strict": True},
        }
    if request.tools:
        params["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in request.tools
        ]
        if request.tool_choice:
            params["tool_choice"] = _OPENAI_TOOL_CHOICE[request.tool_choice]
    return params


def _openai_tool_use(index: int, id: str | None, name: str, arguments: str) -> ToolUse:
    try:
        data = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise ProviderError(
            "The model returned tool arguments that are not a JSON object", retryable=True
        )
    # Some servers give no id: the results still need one to answer the call.
    return ToolUse(id or f"call_{index}", name, data)


def _openai_stop(finish: str | None, tool_calls: tuple[ToolUse, ...]) -> StopReason:
    stop = _OPENAI_STOP.get(finish, "other")
    # Some servers end a turn of tool calls with "stop".
    return "tool_use" if tool_calls and stop == "end" else stop


# --- Operations -------------------------------------------------------------


async def complete(config: ModelConfig, request: CompletionRequest) -> Completion:
    try:
        if config.provider == "anthropic":
            async with _anthropic(config) as client:
                message = await client.beta.messages.create(
                    **_anthropic_params(config, request, DEFAULT_MAX_TOKENS)
                )
            completion = _anthropic_completion(message)
        else:
            async with _openai(config) as client:
                response = await client.chat.completions.create(**_openai_params(config, request))
            choice = response.choices[0]
            tool_calls = tuple(
                _openai_tool_use(index, call.id, call.function.name, call.function.arguments)
                for index, call in enumerate(choice.message.tool_calls or ())
                if getattr(call, "function", None) is not None
            )
            completion = Completion(
                text=choice.message.content or "",
                model=response.model,
                input_tokens=response.usage.prompt_tokens if response.usage else 0,
                output_tokens=response.usage.completion_tokens if response.usage else 0,
                stop_reason=_openai_stop(choice.finish_reason, tool_calls),
                tool_calls=tool_calls,
            )
    except _SDK_ERRORS as exc:
        raise _error(exc, request) from exc
    return _parse_json(completion, request.json_schema)


async def stream(
    config: ModelConfig, request: CompletionRequest
) -> AsyncIterator[str | ToolInput | Completion]:
    """Text deltas and fragments of tool arguments, then the final :class:`Completion`."""
    try:
        if config.provider == "anthropic":
            async with (
                _anthropic(config) as client,
                client.beta.messages.stream(
                    **_anthropic_params(config, request, DEFAULT_STREAM_MAX_TOKENS)
                ) as events,
            ):
                async for event in events:
                    if event.type != "content_block_delta":
                        continue
                    if event.delta.type == "text_delta":
                        yield event.delta.text
                    elif event.delta.type == "input_json_delta":
                        yield ToolInput(event.delta.partial_json)
                message = await events.get_final_message()
            yield _anthropic_completion(message)
            return
        model, finish, usage = config.model, None, None
        # Tool calls arrive in pieces, each piece with the index of its call.
        calls: dict[int, dict[str, str]] = {}
        async with _openai(config) as client:
            chunks = await client.chat.completions.create(
                **_openai_params(config, request),
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in chunks:
                model = chunk.model or model
                usage = chunk.usage or usage
                for choice in chunk.choices:
                    finish = choice.finish_reason or finish
                    if choice.delta.content:
                        yield choice.delta.content
                    for piece in choice.delta.tool_calls or ():
                        call = calls.setdefault(
                            piece.index, {"id": "", "name": "", "arguments": ""}
                        )
                        call["id"] = call["id"] or piece.id or ""
                        if piece.function is not None:
                            call["name"] = call["name"] or piece.function.name or ""
                            call["arguments"] += piece.function.arguments or ""
                            if piece.function.arguments:
                                yield ToolInput(piece.function.arguments)
    except _SDK_ERRORS as exc:
        raise _error(exc, request) from exc
    tool_calls = tuple(
        _openai_tool_use(index, call["id"], call["name"], call["arguments"])
        for index, call in sorted(calls.items())
    )
    yield Completion(
        text="",  # the gateway assembles the text from the deltas
        model=model,
        input_tokens=usage.prompt_tokens if usage else 0,
        output_tokens=usage.completion_tokens if usage else 0,
        stop_reason=_openai_stop(finish, tool_calls),
        tool_calls=tool_calls,
    )


async def transcribe(
    config: ModelConfig, data: bytes, file_name: str
) -> tuple[str, tuple[int, int]]:
    """The text of a recording and its input and output tokens, when the provider counts them."""
    try:
        async with _openai(config) as client:
            response = await client.audio.transcriptions.create(
                model=config.model, file=(file_name, data)
            )
    except _SDK_ERRORS as exc:
        raise _error(exc) from exc
    usage = getattr(response, "usage", None)
    tokens = (getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0)
    return response.text.strip(), tokens


async def embed(
    config: ModelConfig, texts: list[str], dimensions: int
) -> tuple[list[list[float]], int]:
    """Vectors in the order of ``texts`` and the number of input tokens."""
    vectors: list[list[float]] = []
    tokens = 0
    try:
        async with _openai(config) as client:
            for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
                response = await client.embeddings.create(
                    model=config.model,
                    input=texts[start : start + EMBEDDING_BATCH_SIZE],
                    dimensions=dimensions,
                    encoding_format="float",
                )
                vectors += [item.embedding for item in sorted(response.data, key=lambda d: d.index)]
                tokens += response.usage.prompt_tokens if response.usage else 0
    except _SDK_ERRORS as exc:
        raise _error(exc) from exc
    if any(len(vector) != dimensions for vector in vectors):
        raise ProviderError(
            f"The embedding model does not return vectors of {dimensions} dimensions "
            "(SYNA_EMBEDDING_DIMENSIONS)",
            retryable=False,
        )
    return vectors, tokens
