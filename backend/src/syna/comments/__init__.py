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

Someone who may only view a page cannot write the anchor mark of their thread (their
document edits are dropped): ``POST /comment-threads/{id}/anchor`` has the server write it
with ``rooms.write``, for the person who opened the thread, and nothing else in the page
(``syna.pages.document.anchor_passage``).

A thread can carry a suggested edit of the block it is on (``syna.comments.suggestions``):
whoever reads the page suggests, an editor accepts and only then the page changes.

``GET /comment-threads/mine`` lists the threads of a person with the title of what they are
on and the last comment, and what they have not read: a position per person and thread
(``comment_thread_reads``), moved by ``POST /comment-threads/{id}/read`` and by writing in
the thread.

Events: ``comment_thread.create``, ``comment.reply``, ``comment.mention``,
``comment_thread.resolve``, ``comment_thread.reopen`` and ``comment.edit``
(not audited; their payload has ids and ``recipient_ids`` for notifications,
see ``syna.comments.service``), and ``comment.delete`` (audited).

Realtime events (``syna.realtime``), to the people who can read the target when the
event is delivered (the kind of recipients ``comment_target:<type>``, registered with
each target type): ``comment_thread.created``, ``comment_thread.resolved``,
``comment_thread.reopened``, ``comment_thread.deleted`` (its last comment was deleted),
``comment.created`` (a reply), ``comment.updated`` and ``comment.deleted``. The data is
``{"target_type", "target_id", "target_version", "thread_id", "comment_id"}``: ids and the
version of the target (null for a memory item), never text. The web app loads the
thread again. Reactions announce nothing.
"""

CAPABILITIES = ("comments",)

# The subscribers that delete the threads of purged targets are registered on import,
# with the sources and kinds of comments in the notification centre.
from syna.comments import notifications as _notifications  # noqa: E402, F401
from syna.comments import service as _service  # noqa: E402, F401
