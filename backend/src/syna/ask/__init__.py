"""Ask Syna: answers grounded in what the asker can read, with citations.

Public API (``syna.ask.service``), for other domains
-----------------------------------------------------
* ``answer(session, principal, question, *, workspace_ids=None,
  project_ids=None, history=None) -> AskResult`` and ``stream(...)``, which
  yields an ``AskStart``, text deltas, then the ``AskResult``.
* ``answer_shared(session, principals, question, *, workspace_id,
  audience_id=None) -> AskResult`` and ``stream_shared(...)``: from what every
  one of several readers can access, for an answer posted where they all read
  it (``@Syna`` in a conversation). Nothing is saved or logged. It answers the
  mentions of the assistant in conversations (``syna.ask.mentions``).

The pipeline, its trust rules and the outcomes are described in
``syna.ask.service``; saved conversations and their re-check in
``syna.ask.conversations``; the knowledge health feed and its privacy rules in
``syna.ask.health``; the streaming protocol in ``syna.ask.router``.
"""

CAPABILITIES = ("ask",)

# Saved answers forget what was purged: the subscriber is registered on import.
from syna.ask import conversations as _conversations  # noqa: E402, F401

# The assistant in conversations answers through this domain: registered on import.
from syna.ask import mentions as _mentions  # noqa: E402, F401
