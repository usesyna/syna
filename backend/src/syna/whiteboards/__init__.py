"""Whiteboards: an Excalidraw scene per whiteboard, edited together in realtime.

A whiteboard belongs to a project and has a confidentiality level, like a page.
It sits at the level of the project, not in the page tree.

* ``syna.whiteboards.document``: the layout of the Yjs document the frontend
  must use (``elements`` and ``files``) and what the server derives from it.
* ``syna.whiteboards.realtime``: the room per whiteboard, on the machinery of
  ``syna.pages.realtime``. ``WS /api/v1/realtime/whiteboards/{id}``, spoken by the
  stock ``y-websocket`` provider: ``new WebsocketProvider(wsOrigin +
  "/api/v1/realtime/whiteboards", id, ydoc)``.
* ``syna.whiteboards.service``: ``visible_whiteboards`` (whiteboards a principal
  can read, as a ``Select`` to compose), ``get_whiteboard``, levels, trash,
  ``store_content``, the memory mirror and ``purge_expired_trash`` (for a scheduler).
* ``syna.whiteboards.cards``: what each card of a whiteboard (a page, a database
  or a whiteboard shown on it) is for a reader, and the whiteboards that show a target.
* ``syna.whiteboards.tasks``: ``whiteboards.mirror`` copies the text of a
  whiteboard into the memory a little after it changed, ``whiteboards.sweep_mirrors``
  enqueues again the ones whose job was lost, ``whiteboards.purge_trash``.

The memory mirror is an item of kind ``page`` with source and item type
``whiteboard``, at the project and level of the whiteboard. Renaming, moving,
changing the level, trashing and restoring update it in the transaction of the
change; only the text drawn in the scene follows through the job.

Images are attachments (``syna.storage``) uploaded with the whiteboard, at its
level; they follow it when it is raised or moved.

Events (``syna.events``): ``whiteboard.create``, ``whiteboard.rename``,
``whiteboard.change_icon``, ``whiteboard.move``, ``whiteboard.change_level``,
``whiteboard.trash``, ``whiteboard.restore``, ``whiteboard.purge`` and ``whiteboard.change_content``
(not audited). Titles and text travel in the event payload, never in the audit
metadata.
"""

CAPABILITIES = ("whiteboards",)
