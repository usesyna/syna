"""Connections: configured connectors that feed the memory, and the sync engine.

A connection is an instance of a connector (``syna.connections.registry``
lists the installed ones) with its settings, its encrypted secrets, a target
project and level, and a state: ``draft`` while it is set up, ``active``,
``paused``, ``error`` (a person must fix something) and ``disabled`` (being
removed). Shared connections belong to the workspace admins; personal ones to
their owner, and by default what they import is restricted to an audience of
that owner alone.

Guided setup
------------
Create a draft, then ``check`` (do the credentials work?), ``discover`` (what
can be imported), choose (save the ids in the configuration), ``estimate`` (how
much, how long), preview the audience (who will read it), and ``activate``.
Every step answers with a structured result and a sentence; connector errors
become a stable code (``syna.connections.errors.ProblemCode``) with a message
and a fix.

Sync engine (``syna.connections.engine``)
-----------------------------------------
A periodic job enqueues the active connections whose ``next_sync_at`` is due;
a run takes a lease so only one runs per connection, drives the connector's
``pull`` from the stored cursor, writes items through the memory service and
persists the cursor with them at each checkpoint. An empty cursor is a full
sync, after which what was not seen is swept. Rate limits and outages back
off; authentication, permission and configuration errors stop the connection
in ``error`` until someone retries; repeated failures stop it too. Items the
source restricts are kept at the top level of the workspace; when the source
lifts the restriction, a person decides (``accept_unrestricted`` lowers the
item through the audited lowering of the memory). Each run writes one audit
event with its totals, never one per item.

Webhooks arrive on ``POST /api/v1/hooks/{hook_id}``: the connector
authenticates the raw body, the delivery id drops replays, and a job writes
the items through the same path as a sync.

For other domains
-----------------
* ``service.list_connections(session, principal, workspace_id=None)``: the
  connections a caller can see (and act through).
* ``service.run_action(session, principal, connection_id, name, data)``: run a
  write-back action with its permission checks, validation and audit; failures
  raise ``ConnectionFailure`` carrying the problem. Commit in both cases.
* ``engine.run_sync(connection_id, force=True, transport=None)``: run a sync
  inline, without the worker (tests, sample data). The connection must be
  active and committed.
* ``engine.apply_delivery(delivery_id)`` and ``engine.remove_connection(id)``:
  the work of the other jobs, inline.

Events: ``connection.create``, ``update``, ``retarget`` (target before and
after with the audience sizes), ``activate``, ``request_sync``, ``pause``,
``resume``, ``retry``, ``delete``, ``purge``, ``sync`` (one per run, with its
totals), ``run_action``, ``accept_unrestricted``, ``keep_restricted``.
"""

CAPABILITIES = ("connections",)
