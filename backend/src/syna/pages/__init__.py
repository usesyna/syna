"""Pages: the tree, the collaborative documents, revisions and trash.

What other domains may use:

* ``syna.pages.service``: :func:`~syna.pages.service.visible_pages` (pages a
  principal can read, as a ``Select`` to compose), ``get_page`` (one page with
  the caller's access, or 404), ``breadcrumbs`` and
  :func:`~syna.pages.service.purge_expired_trash` (for a scheduler).
* ``syna.pages.realtime.rooms``: ``flush(page_id)`` stores the pending edits of
  a page that is being edited, ``update_text`` replaces the content of a doc
  page with a version check.
* ``syna.pages.document``: the layout of the Yjs document and the conversions
  to plain text and ProseMirror JSON.
* ``syna.pages.markdown``: ``markdown_to_page_content`` (Markdown, optionally
  with Obsidian wikilinks, to the ProseMirror JSON that
  ``document.replace_content`` writes) and ``page_content_to_markdown``.

Events (``syna.events``): ``page.create``, ``page.rename``, ``page.move``,
``page.change_level``, ``page.trash``, ``page.restore``, ``page.purge``,
``page_revision.create`` and ``page.change_content``. Titles and text travel in
the event payload, never in the audit metadata.
"""

CAPABILITIES = ("pages",)
