"""Pages: the tree, the collaborative documents, revisions and trash.

What other domains may use:

* ``syna.pages.service``: :func:`~syna.pages.service.visible_pages` (pages a
  principal can read, as a ``Select`` to compose), ``get_page`` (one page with
  the caller's access, or 404), ``breadcrumbs`` and
  :func:`~syna.pages.service.purge_expired_trash` (run daily by the
  ``pages.purge_trash`` task).
* ``syna.pages.realtime.rooms``: ``flush(page_id)`` stores the pending edits of
  a page that is being edited, ``update_text`` replaces the content of a doc
  page with a version check.
* ``syna.pages.document``: the layout of the Yjs document and the conversions
  to plain text and ProseMirror JSON.

Events (``syna.events``): ``page.create``, ``page.rename``, ``page.move``,
``page.change_level``, ``page.trash``, ``page.restore``, ``page.purge``,
``page_revision.create`` and ``page.change_content``. Titles and text travel in
the event payload, never in the audit metadata.
"""

CAPABILITIES = ("pages",)
