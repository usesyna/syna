"""Values and errors of the model gateway."""

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

Slot = Literal["chat", "fast", "embedding"]
ProviderName = Literal["anthropic", "openai_compatible"]
# A tool call the model asked for is recorded in the ledger too, with no tokens.
Operation = Literal["completion", "embedding", "tool", "transcription"]
# ``tool_use``: the model stopped to have the tools of ``Completion.tool_calls`` run.
StopReason = Literal["end", "max_tokens", "refusal", "tool_use", "other"]
# ``auto``: the model decides; ``any``: it must call a tool; ``none``: it must not.
ToolChoice = Literal["auto", "any", "none"]

SLOTS: tuple[Slot, ...] = get_args(Slot)


@dataclass(frozen=True, slots=True)
class TextBlock:
    text: str


@dataclass(frozen=True, slots=True)
class ToolUse:
    """A tool call of the model: in an assistant message, and in ``Completion.tool_calls``."""

    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a tool returned, sent back in a user message for the call ``tool_use_id``."""

    tool_use_id: str
    content: str
    is_error: bool = False


ContentBlock = TextBlock | ToolUse | ToolResult


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["user", "assistant"]
    content: str | list[ContentBlock]

    def text(self) -> str:
        """Everything the message sends as text: its text, tool inputs and tool results."""
        if isinstance(self.content, str):
            return self.content
        parts = []
        for block in self.content:
            if isinstance(block, TextBlock):
                parts.append(block.text)
            elif isinstance(block, ToolUse):
                parts.append(f"{block.name} {json.dumps(block.input)}")
            else:
                parts.append(block.content)
        return "\n".join(parts)


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    # The JSON schema of the tool's input, an object.
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    # The model that produced the answer, as reported by the provider.
    model: str
    input_tokens: int
    output_tokens: int
    stop_reason: StopReason
    # The parsed JSON when a schema was requested and the answer is complete.
    data: Any = None
    # The tools the model asked to run, in order; set when ``stop_reason`` is ``tool_use``.
    tool_calls: tuple[ToolUse, ...] = ()
    # Of ``input_tokens``, those read from the provider's cache and those written to it.
    cache_read: int = 0
    cache_written: int = 0


@dataclass(frozen=True, slots=True)
class Embeddings:
    vectors: list[list[float]]
    # Identity of the vectors: compare a query only with vectors of the same model.
    model: str
    dimensions: int
    input_tokens: int


@dataclass(frozen=True, slots=True)
class ModelConfig:
    """The effective configuration of a slot."""

    provider: ProviderName
    model: str
    base_url: str | None
    api_key: str = field(repr=False)
    source: Literal["workspace", "instance"]
    # The endpoint accepts tool definitions; see ``syna.llm.settings.supports_tools``.
    tools: bool = False


@dataclass(slots=True)
class LlmCall:
    """What the middlewares see of a call. ``before`` hooks may refuse it by raising."""

    operation: Operation
    slot: Slot
    feature: str
    workspace_id: uuid.UUID | None
    user_id: uuid.UUID | None
    # Highest confidentiality rank of the content sent in the call.
    max_level_rank: int
    provider: ProviderName
    model: str
    # The workspace's external processing ceiling; None when there is none.
    ceiling_rank: int | None


@dataclass(frozen=True, slots=True)
class Usage:
    model: str
    input_tokens: int
    output_tokens: int
    cache_read: int = 0
    cache_written: int = 0


class LlmError(Exception):
    """Base of the gateway errors; ``str()`` is a message fit for an administrator."""


class NotConfigured(LlmError):
    """No model is configured for the slot: features show a degraded state."""

    def __init__(self, slot: Slot, message: str | None = None) -> None:
        self.slot = slot
        super().__init__(message or f"No model is configured for {slot}")


class CeilingExceeded(LlmError):
    """The content is above the workspace's external processing ceiling."""


class ProviderError(LlmError):
    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool) -> None:
        self.status_code = status_code
        self.retryable = retryable
        super().__init__(message)


class ToolsUnsupported(ProviderError):
    """The provider refused a request because the model or the endpoint takes no tools."""

    def __init__(self, *, status_code: int | None = None) -> None:
        super().__init__(
            "This model does not accept tools", status_code=status_code, retryable=False
        )
