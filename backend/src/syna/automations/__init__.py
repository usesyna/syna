"""Automations: rules that summarise, extract facts, classify, notify, act and write pages.

A rule (``automation_rules``) belongs to a workspace and optionally a project.
It has a trigger, typed conditions and one action (shapes in
``syna.automations.schemas``) and runs with the access of its owner, checked
again on every run. The built-in behaviours ship as default rules created for
every workspace (``defaults``): they can be edited, disabled and restored.

Modules
-------
* ``schemas``: trigger, conditions and action shapes, and the API models.
* ``service``: creating, changing and listing rules, with their permissions:
  editors of a project manage its rules, admins the workspace-wide ones, and
  members see the rules on content they can read.
* ``defaults``: the default rules and their restoration.
* ``triggers``: ``syna.events`` subscribers (memory items and pages, debounced
  through ``syna.jobs`` with idempotency keys) and the schedule.
* ``engine``: one run of a rule: owner access, limits, budget, run history.
* ``actions``: what each action does, and the model calls through ``syna.llm``.
* ``living``: the page regions rules own (living blocks and digests).
* ``origin``: content written by a rule does not trigger rules.
* ``provenance``: a block's content is blanked when what it came from leaves its page's scope.

Trust
-----
* A run reads only what its owner can read at that moment. An owner who lost
  access to the workspace, or the role the rule needs (editor of its project,
  admin for a workspace-wide rule), pauses the rule with a reason; an admin can
  take ownership.
* Derived content never widens the audience: summaries and labels live on their
  item, facts follow ``memory.create_fact``, and a block written into a page uses
  only sources every reader of that page can read: at or below the page's level,
  in the page's project or in projects open to the whole workspace, never
  content of a private audience. That scope comes from the page, not the owner.
* Items above the workspace's external processing ceiling are never sent to a
  model: they count as ``skipped: confidentiality``.
* Source text is delimited as data in every prompt and the output is parsed
  against a strict schema: labels from the rule's set, facts and statements that
  cite only the sources they were given. Model output never chooses an action, a
  recipient or a connection.
* Per-rule and per-workspace rate limits, a daily budget of model calls,
  idempotent runs, backoff on provider errors and a pause after repeated
  failures keep a rule from running away.

Events
------
``automation_rule.create``, ``.update``, ``.delete``, ``.restore_default``,
``.take_ownership``, ``.pause``, ``.resume``, ``.detach_block``, ``.ask_waiting``,
``.drop_waiting`` and one
``automation_rule.run`` per run (with its counts) are audited.
``automation.notify`` (not audited) carries the ids of the item, the rule and the
recipients for the notifications domain.
"""

CAPABILITIES = ("automations",)

# The subscribers are registered on import.
from syna.automations import provenance as _provenance  # noqa: E402, F401
from syna.automations import triggers as _triggers  # noqa: E402, F401
from syna.pages import new_readers as _new_readers  # noqa: E402, F401
