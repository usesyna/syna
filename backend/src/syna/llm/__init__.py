"""The model gateway: the only way Syna calls a model provider.

Public API
----------
Calls (each resolves the slot for the workspace, runs the middleware chain and
records the usage):

* :func:`complete`: ``await complete([Message("user", "...")], feature="chat.answer",
  max_level_rank=rank, workspace_id=..., user_id=..., slot="chat", system=...,
  max_tokens=..., json_schema=...)`` returns a :class:`Completion` (``text``,
  ``model``, tokens, ``stop_reason``; ``data`` holds the parsed JSON when a
  JSON schema was given; with Anthropic the schema must close every object
  with ``additionalProperties: false``).
* :func:`stream`: same arguments without ``json_schema``; checks the call when
  awaited, then returns a :class:`CompletionStream`: ``async for text in
  stream`` yields text deltas and ``stream.completion`` is set at the end.
* Tools: both take ``tools=[ToolDefinition(name, description, input_schema)]``
  and ``tool_choice`` (``auto``, ``any``, ``none``). A model that wants tools
  run stops with ``stop_reason == "tool_use"`` and lists them in
  ``Completion.tool_calls`` (:class:`ToolUse`: ``id``, ``name``, ``input``), at
  the end of a stream too. The next call sends back the assistant's turn,
  ``Message("assistant", [TextBlock(text), *tool_calls])``, then
  ``Message("user", [ToolResult(tool_use_id, content, is_error)])``. Message
  content is a string or such a list of blocks.
* :func:`embed`: ``await embed(texts, feature=..., max_level_rank=...,
  workspace_id=...)`` returns :class:`Embeddings`: one vector of
  ``SYNA_EMBEDDING_DIMENSIONS`` per text, in order, and the ``model`` that
  produced them; store it with the vectors and compare only same-model vectors.

* :func:`transcribe`: the text of a recording, from ``SYNA_TRANSCRIPTION_MODEL`` at the endpoint
  of the embeddings.

``feature`` names what the call is for (``chat.answer``, ``memory.embed``,
``automation.summary``); usage is reported per feature. ``max_level_rank`` is
the highest confidentiality rank of the content in the call: callers filter out
content above the workspace's external processing ceiling first, and the
gateway refuses the call with :class:`CeilingExceeded` if they did not.
``workspace_id=None`` is for instance-level calls, without ceiling.

Errors, all :class:`LlmError` with a message fit for an administrator:
:class:`NotConfigured` (the slot has no model: show the degraded state),
:class:`CeilingExceeded`, :class:`ProviderError` (``retryable`` tells whether
a job should try again) and its subclass :class:`ToolsUnsupported` (the
provider refused the tools of the request: answer without them).

:func:`supports_tools` tells whether the model of a configuration accepts tools.
:func:`record_tool_call` records a tool the model had run in the usage ledger
(``await record_tool_call("search", feature="ask.agent.tool", workspace_id=...,
user_id=...)``): operation ``tool``, the tool's name as the model, no tokens.

Slots: ``chat`` (answers), ``fast`` (automations), ``embedding``. Instance
defaults come from the environment (``syna.llm.config``); a workspace can
override a slot (``syna.llm.settings``, ``/workspaces/{id}/models``).

Extensions add middlewares with ``registry.add_llm_middleware`` (see
``syna.llm.middleware``).
"""

from syna.instance import services
from syna.llm.config import instance_config
from syna.llm.gateway import (
    CompletionStream,
    complete,
    embed,
    record_tool_call,
    stream,
    transcribe,
)
from syna.llm.settings import supports_tools
from syna.llm.types import (
    SLOTS,
    CeilingExceeded,
    Completion,
    ContentBlock,
    Embeddings,
    LlmError,
    Message,
    NotConfigured,
    ProviderError,
    Slot,
    TextBlock,
    ToolChoice,
    ToolDefinition,
    ToolResult,
    ToolsUnsupported,
    ToolUse,
)

__all__ = [
    "SLOTS",
    "CeilingExceeded",
    "Completion",
    "CompletionStream",
    "ContentBlock",
    "Embeddings",
    "LlmError",
    "Message",
    "NotConfigured",
    "ProviderError",
    "Slot",
    "TextBlock",
    "ToolChoice",
    "ToolDefinition",
    "ToolResult",
    "ToolUse",
    "ToolsUnsupported",
    "complete",
    "embed",
    "record_tool_call",
    "stream",
    "supports_tools",
    "transcribe",
]

CAPABILITIES = ("models",)

for _slot in SLOTS:
    services.register(f"{_slot}_model", lambda slot=_slot: instance_config(slot) is not None)
