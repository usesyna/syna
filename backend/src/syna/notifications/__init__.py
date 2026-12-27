"""Notifications: the notification centre of each person, and what they chose about it.

A notification stores references, never text (``models.Notification``): where
it happened (its *source*: a conversation, a page, a memory item) and what it is
about (its *target*: a message, a comment, the conversation itself). Lists and
counts read it through the access of the reader at that moment, so a
notification about something they can no longer read disappears from both.

For other domains (``syna.notifications.registry``)
---------------------------------------------------
* ``register_source(source)``: a kind of place, with ``readable(principal,
  workspace_id)`` (SQL of the ids the principal reads now), ``readers`` (who
  among some people reads one now), ``silenced`` (who muted one) and
  ``render`` (place name, excerpt and path, for one reader).
* ``@on("<event action>")`` on ``async (session, event) -> Iterable[Notice]``: a
  new kind of notification is one such function. A ``Notice`` names the kind,
  the workspace, the people, the source and the target (``Ref(type, id)``),
  the actor and the thread.
* ``create(session, notice)`` and ``publish(session, created)``: for a domain that
  computes its recipients itself. ``create`` never notifies the actor, a
  deactivated account, someone who cannot read the source or someone who
  silenced it, and creates a notification once per person, kind and target.
* ``forget(session, source=..., target=..., thread_id=...)``: when something is
  deleted or purged.

Registered now: conversations (``syna.messaging.notifications``: mentions,
direct messages, thread replies, every message of a conversation set to
``all``, being added to a channel) and the targets of comments, pages and
memory items (``syna.comments.notifications``: mentions, replies in a thread one
takes part in, threads opened on what one created, threads resolved).

API: ``GET /notifications`` (paged, unread, by workspace), ``GET
/notifications/counts``, ``PATCH /notifications/{id}``, ``POST
/notifications/read`` (all, a workspace, a conversation, a page, a thread, a
message), ``GET``/``PATCH /notifications/settings``.

Outside the app (``add_delivery``): e-mail (``syna.notifications.email``, when
SMTP is configured: unread after the person's delay, one e-mail per place,
``POST /notifications/email/unsubscribe`` for the signed one-click link, ``POST
/notifications/email/test`` for instance admins) and push
(``syna.notifications.push``, with the keys of ``SYNA_VAPID_*``: devices under
``/notifications/push/subscriptions``, a test per device, the public key in
``GET /instance`` as ``push_public_key``).

Realtime (``syna.realtime``), to the person on all their devices:
``notification.created`` ``{"kind", "workspace_id", "source": {"type", "id"},
"target": {"type", "id"}, "thread_id", "conversation_id", "message_id",
"actor_id"}`` and ``notification.read`` ``{"conversation_ids", "sources"}``: the
client loads its list and counts again. Opening a conversation (its read
position, ``syna.messaging.reads``) reads its notifications.
"""

from syna.notifications import channels


def capabilities() -> tuple[str, ...]:
    """``email_notifications`` while e-mail is configured. ``GET /instance`` adds
    ``push_notifications`` while push is on, which an instance admin decides."""
    found = ["notifications"]
    if channels.email_available():
        found.append("email_notifications")
    return tuple(found)


# The deliveries outside the app are registered on import.
from syna.notifications import email as _email  # noqa: E402, F401
from syna.notifications import push as _push  # noqa: E402, F401
