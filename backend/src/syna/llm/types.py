"""Values and errors of the model gateway."""

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

Slot = Literal["chat", "fast", "embedding"]
ProviderName = Literal["anthropic", "openai_compatible"]
Operation = Literal["completion", "embedding"]
StopReason = Literal["end", "max_tokens", "refusal", "other"]

SLOTS: tuple[Slot, ...] = get_args(Slot)


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["user", "assistant"]
    content: str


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
