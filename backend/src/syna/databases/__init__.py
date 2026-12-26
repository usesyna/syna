"""Databases: structured collections of rows with typed properties, views and formulas.

A database is a page of kind ``database`` with a schema (``databases``); each
row is a child page of kind ``row`` with its values (``database_rows``), so it
has a body, revisions, a level and a place in the trash like any page. Views
live in ``database_views``, row templates in ``database_templates``. See
:mod:`syna.databases.models` for the storage of values.

What other domains may use (automations, MCP, sample data):

* :mod:`syna.databases.service`: ``create_database(session, principal, access,
  title=, icon=, description=, parent_id=, level_rank=, properties=)``,
  ``add_property(session, principal, found, name=, type=, config=, before_id=)``,
  ``update_property``, ``move_property``, ``convert_property(..., dry_run=)``,
  ``delete_property``, ``restore_property``.
* :mod:`syna.databases.rows`: ``create_row(session, principal, found, title=,
  icon=, values=, level_rank=, template_id=, body=)``, ``update_row(session,
  principal, found_row, values=, title=, icon=, base_version=)``,
  ``create_rows(session, principal, found, [(title, values)])`` (many rows in a
  few writes, as an import does), ``bulk_update``, ``bulk_trash``,
  ``bulk_restore``, ``duplicate_row``, ``read_row`` and
  ``row_text(session, row_id, principal=None)``: the row as plain text (title,
  then ``Property: value`` lines) for search and the memory mirror, and
  ``row_values(...)``: the same as ``(title, [(property name, text)])``.
* :mod:`syna.databases.query`: ``query(session, principal, found,
  QuerySpec(view_id=, filter=, filter_mode=, sorts=, group_by=, group=,
  search=, cursor=, limit=))``.
* :mod:`syna.databases.calculations`: ``calculate(session, principal, found,
  QuerySpec(...), calculations=None)``: the calculations of a view under its
  columns and per group, over what the caller can read.
* :mod:`syna.databases.access`: ``get_database`` and ``get_row`` (404 when out
  of reach), and :class:`~syna.databases.access.Reader`.
* :mod:`syna.databases.formula`: the formula language.

Events (``syna.events``): ``database.create``, ``database.update``,
``database.export``, ``database.import``, ``database_property.create``,
``.update``, ``.move``, ``.delete``, ``.restore``, ``.convert``,
``database_view.create`` and ``.delete`` (audited), ``database_view.update``,
``database_row.create``, ``database_row.update`` and ``database_row.move`` (not
audited: signals with the changed values in the payload, for a realtime
channel), ``database_row.bulk_update``, ``database_row.bulk_trash``,
``database_row.bulk_restore``,
``database_template.save`` and ``.delete``. Rows also emit the page events
(``page.create``, ``page.rename``, ``page.trash``...). Names, titles and values
travel in the payload, never in the audit metadata.
"""

CAPABILITIES = ("databases",)

# The mirror of rows and databases in the memory is kept in step on import.
# And the message a client sends about the cell its person is on.
from syna.databases import cell_presence as _cell_presence  # noqa: E402, F401
from syna.databases import mirror as _mirror  # noqa: E402, F401

# So are the readers of the rows of a restricted database.
from syna.databases import row_access as _row_access  # noqa: E402, F401

# And the cells a model fills by itself.
from syna.databases import ai_fill as _ai_fill  # noqa: E402, F401  # isort: skip

# And what waits for people who are invited: the notification when they join.
from syna.databases import handover as _handover  # noqa: E402, F401  # isort: skip
