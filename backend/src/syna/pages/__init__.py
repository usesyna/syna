"""Pages: the tree, the collaborative documents, revisions and trash.

What other domains may use:

* ``syna.pages.service``: :func:`~syna.pages.service.visible_pages` (pages a
  principal can read, as a ``Select`` to compose), ``get_page`` (one page with
  the caller's access, or 404), ``breadcrumbs`` and
  :func:`~syna.pages.service.purge_expired_trash` (run daily by the
  ``pages.purge_trash`` task).
* ``syna.pages.realtime.rooms``: ``flush(page_id)`` stores the pending edits of
  a page that is being edited; ``write(page_id, change, base_version=,
  editor_id=)`` is the one way to change a document from the server while people
  edit it (in this process or another), with an optional version check;
  ``update_text`` replaces the content of a doc page with plain text through it.
* ``syna.pages.document``: the layout of the Yjs document, the conversions
  to plain text and ProseMirror JSON, and the inline nodes that cite memory
  items and mention pages.
* ``syna.pages.references``: ``references_of(page)`` (what a page cites and
  links to), ``backlinks_of(item or page, principal)`` (the pages pointing at
  it that the caller can open) and ``resolve`` (the references of a page as a
  reader may see them).
* ``syna.pages.mirror``: every page has a mirror item in the memory, kept in
  step by the events below; ``backfill`` mirrors pages that have none.
* ``syna.pages.markdown``: ``markdown_to_page_content`` (Markdown, optionally
  with Obsidian wikilinks, to the ProseMirror JSON that
  ``document.replace_content`` writes) and ``page_content_to_markdown``.

Events (``syna.events``): ``page.create``, ``page.rename``, ``page.move``,
``page.change_level``, ``page.trash``, ``page.restore``, ``page.purge``,
``page_revision.create`` and ``page.change_content``. Titles and text travel in
the event payload, never in the audit metadata.
"""

CAPABILITIES = ("pages",)

# The subscribers that keep the memory mirror in step are registered on import.
from syna.pages import mirror as _mirror  # noqa: E402, F401
