"""Contradicting facts: detected after a fact is approved, resolved by a reviewer.

Public API (``syna.contradictions.service``)
--------------------------------------------
* ``check(fact_id)``: the worker's job, enqueued for every fact created
  approved or approved later, and when the text of a fact changes: a pair is
  bound to the texts it compared. Again once the vectors of a fact are written:
  two facts checked before either had vectors find each other then. Exact
  duplicates without a model, then the nearest facts by embedding compared by
  the ``fast`` model.
* ``list_pairs`` / ``get_pair`` / ``count_open``: the pairs whose two facts the
  caller can read; ``can_resolve`` when they edit the project.
* ``resolve(session, principal, pair_id, Decision(...))``: keep one, supersede
  with a date, keep both with their contexts, or merge into a new fact.
* ``between(session, item_ids)``: how facts among an answer's passages relate,
  so Ask names an open contradiction instead of choosing.
* ``disagreements(session, principal, item_ids)`` / ``newer_first(...)``: the open
  contradictions of facts that search results and MCP reads show, told only when the
  caller reads both facts; of two, the newer comes first.
"""

from syna import events
from syna.contradictions import service

events.subscribe(
    service.on_fact_event,
    actions=(
        "memory_item.create",
        "memory_item.approve",
        "memory_item.update",
        "memory_item.embed",
    ),
)
