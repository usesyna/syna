"""Comments: threads on pages (database rows included) and memory items.

A thread hangs on a target ``(type, id)`` and is visible to exactly the people
who can read that target at the moment of the request: its comments, its
existence and its count all go away with a level raise or the trash, and come
back with the target. Anyone who can read a target may comment on it.

What other domains may use:

* ``syna.comments.targets``: ``register`` a new kind of target (a resolver
  with ``find`` and ``detached``) and ``readers`` (who can read a target).
* ``syna.comments.service``: ``forget(session, target_type, ids)`` when targets
  are purged. Pages and memory items are handled by the subscribers below.

Events: ``comment_thread.create``, ``comment.reply``, ``comment.mention``,
``comment_thread.resolve``, ``comment_thread.reopen`` and ``comment.edit``
(not audited; their payload has ids and ``recipient_ids`` for notifications,
see ``syna.comments.service``), and ``comment.delete`` (audited).
"""

CAPABILITIES = ("comments",)

# The subscribers that delete the threads of purged targets are registered on import,
# with the sources and kinds of comments in the notification centre.
from syna.comments import notifications as _notifications  # noqa: E402, F401
from syna.comments import service as _service  # noqa: E402, F401
