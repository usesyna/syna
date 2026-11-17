"""The middleware chain around every model call.

A middleware has two hooks. ``before(call)`` runs in chain order before the
provider is called and refuses the call by raising an ``LlmError``.
``after(call, usage)`` runs in reverse order once the provider answered (for a
stream, when it ends; once too when it fails midway or its reader stops it,
with an estimate of the tokens when the provider gave no count). The chain is:
the external processing ceiling, the middlewares extensions added with
``registry.add_llm_middleware``, the usage ledger.
"""

from typing import Protocol

from syna.db import SessionLocal
from syna.extensions import registry
from syna.llm.models import LlmUsage
from syna.llm.pricing import estimate_cost
from syna.llm.types import CeilingExceeded, LlmCall, Usage


class Middleware(Protocol):
    async def before(self, call: LlmCall) -> None: ...

    async def after(self, call: LlmCall, usage: Usage) -> None: ...


class CeilingMiddleware:
    """Refuse content above the workspace's external processing ceiling.

    Callers pass the highest level of what they send; they filter the content
    beforehand, so this check is the last line, never the filter.
    """

    async def before(self, call: LlmCall) -> None:
        if call.ceiling_rank is not None and call.max_level_rank > call.ceiling_rank:
            raise CeilingExceeded(
                "This content is above the confidentiality level this workspace allows "
                "to send to an external model provider"
            )

    async def after(self, call: LlmCall, usage: Usage) -> None:
        return None


class LedgerMiddleware:
    """Record the tokens and the estimated cost of every answered call."""

    async def before(self, call: LlmCall) -> None:
        return None

    async def after(self, call: LlmCall, usage: Usage) -> None:
        # Its own transaction: the cost is incurred even if the caller rolls back.
        async with SessionLocal() as session:
            session.add(
                LlmUsage(
                    workspace_id=call.workspace_id,
                    user_id=call.user_id,
                    feature=call.feature,
                    operation=call.operation,
                    slot=call.slot,
                    provider=call.provider,
                    model=usage.model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=estimate_cost(usage.model, usage.input_tokens, usage.output_tokens),
                )
            )
            await session.commit()


def chain() -> list[Middleware]:
    return [CeilingMiddleware(), *registry.llm_middlewares, LedgerMiddleware()]
