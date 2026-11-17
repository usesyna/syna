"""Imports of Notion exports and Obsidian vaults into pages.

Flow, built for a person: upload the archive (``POST
/projects/{id}/imports``), which is analyzed at once without creating anything
(the dry run: pages, databases, attachments, what will be skipped or degraded,
who will be able to read the result, earlier imports of the same archive);
optionally change the parent page or the level; confirm; follow the progress;
read the report. An import can be undone as a whole for 7 days: its root page
and everything under it go to the trash as one restorable batch.

The run (``imports.run``) creates everything in one transaction, so a failure
leaves nothing behind; progress is written aside. A sweeper queues stalled runs
again and cancels analyses nobody confirmed for 7 days.

What an archive becomes is described in :mod:`syna.imports.plan`; what is
refused for safety in :mod:`syna.imports.archive`. Attachments stored by an
import follow the project, level and trash state of their page, and are
deleted when the page is purged.

Public API: :func:`syna.imports.service.import_archive` (analyze an archive
without I/O), ``create_import``, ``confirm``, ``run_import``, ``undo``.
"""

CAPABILITIES = ("imports",)
"""Importing Notion exports and Obsidian vaults into pages."""
