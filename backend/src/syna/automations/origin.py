"""Content written by a rule does not trigger rules.

Every write a rule makes (a summary, labels, a fact, a page block) runs inside
:func:`rule_writes`; the event subscribers of ``syna.automations.triggers`` ignore
what is emitted meanwhile. Writes that reach the subscribers later, in another
process, are recognised by what they change instead (see ``triggers``).
"""

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar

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
