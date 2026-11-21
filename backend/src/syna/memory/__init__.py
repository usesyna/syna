"""The unified memory: source items, facts and page mirrors (``memory_items``).

Everything that feeds or reads the memory goes through this package: connector
imports, the ingest API, facts, page mirrors, and later search, chat and MCP.
Other domains never write the tables directly: they call the functions below,
which keep the trust rules. Functions add and flush; the caller commits.

Reading: ``syna.memory.access``
-------------------------------
Every read joins the access scope of ``syna.permissions``; these helpers add the
rules of the memory (the trash is hidden, only approved facts are readable) and
the audience check: an item with an ``audience_id`` (a private channel, a direct
conversation) is read only by the members of that audience, whatever their role.

* ``readable(principal, scope)``: the join condition between ``MemoryItem`` and
  ``permissions.access_scope_cte(principal)``. Use it in every query that returns
  memory to a caller (search, chat retrieval, MCP tools).
* ``readable_items(principal, workspace_id=, project_id=)``: ``SELECT`` of the
  items the principal can read, ready for more filters.
* ``get_readable(session, principal, item_id)``: one item or ``ItemNotFound``.
* ``resolve_references(session, principal, item_ids, workspace_id=)``: for
  citations and links: each id becomes ``AVAILABLE`` (with the item),
  ``REMOVED`` (in a trash the caller can read) or ``RESTRICTED`` (anything else,
  missing ids included). Render the last two as placeholders with no title,
  snippet or count.
* ``evidence_of(session, principal, fact_ids)`` / ``facts_of(session, principal,
  item_id)``: evidence of facts and facts derived from an item, with at most one
  placeholder for what the caller cannot see.
* ``manageable(principal, scope)`` / ``get_manageable(...)``: the editors' view
  (any review status, optionally the trash) behind the write functions.
* ``audience_size(session, workspace_id, project_id, level_rank)``: how many
  people read a level in a project.

Writing: ``syna.memory.service``
--------------------------------
Trusted callers (no principal: the caller decided the audience):

* ``upsert_source_item(session, connection_id=, project_id=, level_rank=,
  source_type=, item=SourceItem, provenance=, seen_at=, audience_id=)``:
  idempotent import by connection and external id; returns
  ``UpsertResult(item, outcome)`` with outcome ``created``, ``updated``,
  ``unchanged`` or ``stale``. Project, level and audience apply on creation only.
* ``set_audience(session, item_ids, audience_id)``: restrict items to an
  audience or clear it; the facts derived from them follow. No endpoint does this.
* ``delete_source_item(session, connection_id=, external_id=, purge=False)``:
  the source deleted an item: trash (or purge) it with its descendants.
* ``sweep_connection(session, connection_id=, seen_before=, purge=False)``:
  after a full sync, remove what the run did not emit.
* ``purge_connection_items(session, connection_id)``: remove a connection's imports.
* ``restrict_source_item(session, item_id, level_rank)``: the source restricts an
  imported item: raise its level (never lowers); derived facts follow.
* ``mirror_page(session, page_id=, project_id=, level_rank=, title=, body=, ...)``
  / ``remove_page_mirror(session, page_id, purge=False)``: the index mirror of a page.
* ``set_summary(session, item_id, summary)``: store an automation's summary.
* ``set_labels(session, item_id, add=, remove=)``: labels an automation assigns.
* ``set_extracted_text(session, item_id, body, body_format=)``: store the text
  extracted from the file of an item (``syna.files``).
* ``purge_item(session, item_id)`` / ``purge_expired(session, now=, limit=)``:
  delete for good; the second is what the daily ``memory.purge_trash`` task calls
  for the trash retention.
* ``create_fact(session, None, origin=FactOrigin.AUTO, ...)``: a fact from an
  automation (see below).

On behalf of a caller (the principal's role, clearance and token limits apply):

* ``ingest(session, principal, project_id=, item=SourceItem, level_rank=,
  client_name=)``: text pushed by a caller, idempotent per external id.
* ``create_note(session, principal, project_id=, title=, body=, ...)``.
* ``create_file_item(session, principal, project_id=, title=, level_rank=,
  metadata=)``: an uploaded file, a source item of type ``file`` whose body
  is filled by text extraction (see ``syna.files``).
* ``create_fact(session, principal, body=, evidence_ids=, project_id=,
  level_rank=, origin=, source_type=, client_name=)``: the derived-content rule:
  the fact lives in the project of its evidence at the highest level among it
  and inherits its audience (evidence of two audiences is refused);
  ``AUTO`` facts (extraction, MCP) follow the project's ``fact_review_mode``.
* ``update_item(session, principal, item_id, changes)``.
* ``raise_level(...)`` / ``lower_level(...)`` -> ``LevelChange(item, audience)``;
  ``preview_level_change(...)`` -> ``AudienceChange``. Lowering is its own
  function on purpose: nothing lowers a level as a side effect.
* ``trash_item(...)`` / ``restore_item(...)``.
* ``review_fact(session, principal, fact_id, decision, review_revision=, title=, body=)`` and
  ``set_verified(session, principal, fact_id, verified)``.
* ``report_item(session, principal, item_id, reason=, note=)`` and
  ``resolve_report(session, principal, report_id, resolution)``.

Inputs live in ``syna.memory.content`` (``SourceItem``, ``Author``,
``Provenance``), errors in ``syna.memory.errors`` (``ItemNotFound``,
``RuleViolation``, ``Conflict``, ``Forbidden``: ``HTTPException`` subclasses, so endpoints let
them through and jobs catch them by type).

Events
------
Emitted through ``syna.events.emit`` in the transaction of the change, with
``target_type="memory_item"`` and metadata ``kind``, ``project_id``,
``source_type``, ``level_rank``, ``audience_id`` (never content):

``memory_item.create``, ``memory_item.update`` (``changed``), ``memory_item.trash``
(``reason``), ``memory_item.restore``, ``memory_item.purge`` (``reason``),
``memory_item.raise_level`` and ``memory_item.lower_level`` (``from``, ``to``,
``audience_before``, ``audience_after``, ``gained``),
``memory_item.change_audience`` (``from``, ``to``), ``memory_item.approve``,
``memory_item.reject``, ``memory_item.verify``, ``memory_item.unverify``; and
``memory_report.create``, ``memory_report.resolve``.

An indexer subscribes to create, update, restore, approve and to trash, purge,
reject; it must still read through ``readable``.

The events of what a connection does to its own items outside a request (sync
runs, webhooks) skip the audit log: the connections domain records one audit
event per run with its totals.
"""

CAPABILITIES = ("fact_review", "ingest", "memory")
