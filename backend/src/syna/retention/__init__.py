"""How long messages are kept: a rule of the workspace, and of a single conversation if an
admin wants (``service``), applied every night in small batches (``run``).

Nothing is deleted without a rule. A workspace on legal hold deletes nothing for good, whatever
its rules say (``syna.workspaces.hold``).
"""
