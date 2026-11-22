"""Content written by a rule does not trigger rules.

Every write a rule makes (a summary, labels, a fact, a page block) runs inside
:func:`rule_writes`; the event subscribers of ``syna.automations.triggers`` ignore
what is emitted meanwhile. Writes that reach the subscribers later, in another
process, are recognised by what they change instead (see ``triggers``).

What a rule wrote in a source through a connection comes back as an imported
item (a webhook, the next sync): it is recognised by its address in the source,
recorded when the rule wrote it (``AutomationOutboundWrite``), and triggers no
rule either (:func:`imported_echo`).
"""

import contextlib
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import timedelta

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.automations.models import AutomationOutboundWrite
from syna.memory.models import MemoryItem

# An item imported this long before the write was recorded can still be its echo: the
# source may send it back while the action is still answering.
ECHO_WINDOW = timedelta(minutes=5)

row_chain: ContextVar[tuple[uuid.UUID, ...]] = ContextVar("syna_row_rule_chain", default=())
row_actor: ContextVar[uuid.UUID | None] = ContextVar("syna_row_rule_actor", default=None)
MAX_ROW_CHAIN = 3

_writing: ContextVar[bool] = ContextVar("syna_rule_writes", default=False)


@contextlib.contextmanager
def rule_writes() -> Iterator[None]:
    token = _writing.set(True)
    try:
        yield
    finally:
        _writing.reset(token)


def written_by_rule() -> bool:
    return _writing.get()


async def imported_echo(session: AsyncSession, item: MemoryItem) -> bool:
    """Whether the item is what a rule wrote in its source, imported back."""
    if item.connection_id is None or not item.url:
        return False
    found = await session.scalar(
        select(
            exists().where(
                AutomationOutboundWrite.connection_id == item.connection_id,
                AutomationOutboundWrite.url == item.url,
                AutomationOutboundWrite.created_at <= item.created_at + ECHO_WINDOW,
            )
        )
    )
    return bool(found)


@contextlib.contextmanager
def row_writes(chain: tuple[uuid.UUID, ...], actor: uuid.UUID | None) -> Iterator[None]:
    chain_token = row_chain.set(chain)
    actor_token = row_actor.set(actor)
    try:
        with rule_writes():
            yield
    finally:
        row_actor.reset(actor_token)
        row_chain.reset(chain_token)
