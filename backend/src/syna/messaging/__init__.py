"""Messaging: channels, direct conversations and their messages.

A channel belongs to a project and has a confidentiality level: it is content
like any other, readable through ``syna.permissions``. A private channel is
also restricted to its members. Direct and group conversations belong to a
workspace and to their participants. Workspace owners and admins and instance
admins read private channels and direct conversations only when they are part
of them. Everyone who can read a conversation can post in it.

Modules
-------
* :mod:`~syna.messaging.access`: the one rule of who reads a conversation.
  ``readable_conversations(principal)`` is the SQL every query joins,
  ``require_access`` the check of every endpoint, ``readers`` the reverse
  lookup used to deliver events and notifications.
* :mod:`~syna.messaging.conversations`: channels, direct conversations,
  settings, members. A private channel always has a manager while it has
  members: when the last one leaves or is removed from the workspace, the
  longest-standing member takes over (``conversation_member.change_role`` with
  ``via: "succession"``); left without members, it is archived. Who makes a
  channel without a manager private becomes its manager.
* :mod:`~syna.messaging.messages`: posting, threads, references, reactions,
  attachments, edits, deletion, pins, saved messages, history.
* :mod:`~syna.messaging.notifications` and :mod:`~syna.messaging.reads`: who is
  notified of a message (conversations are a source of the notification centre,
  ``syna.notifications``); read positions, unread counts, the list of message
  notifications.
* :mod:`~syna.messaging.unread`: the job that sends members their unread counts after new
  messages.
* :mod:`~syna.messaging.guests`: guests, people who only take part in the
  channels they were added to; invitations, contacts, becoming a member.
* :mod:`~syna.messaging.presence`: custom status, away by hand, paused notifications
  as others see them, and typing indicators.
* :mod:`~syna.messaging.search`: full-text search of messages.
* :mod:`~syna.messaging.mirror`: conversations in the memory (``syna.memory``),
  where search and answers find them: who reads an item is who reads the
  conversation, with ``exclude_from_memory`` and the workspace setting
  ``index_direct_messages``.
* :mod:`~syna.messaging.throttle`: how many messages and typing signals a
  person sends per minute (429 ``messaging.rate_limited``); it does not apply
  to ``messages.create_message``.

For other domains
-----------------
* ``messages.create_message(session, conversation, author_id, body=...,
  thread_root_id=None, broadcast=False, attachment_ids=())``: add a message on
  behalf of a user once the caller has decided they may post (a bot, an
  integration, a scheduled message). ``messages.post_message(session, access,
  ...)`` posts as the caller of a request.
* ``access.require_access(session, principal, conversation_id)`` and
  ``messages.require_message(session, principal, message_id)``: read something
  as a principal, with 404 when it is out of reach.
* ``messages.serialize(session, messages)``: messages as the API returns them.
* ``conversations.conversation_placement(session, conversation)``: who the
  content of a conversation is for: project and level, plus the people when it
  is private.

Events (``syna.events``)
------------------------
Audited, for channels: ``conversation.create``, ``conversation.update``,
``conversation.change_level``, ``conversation.change_visibility``,
``conversation.change_memory``, ``conversation.archive``,
``conversation.unarchive``, ``conversation_member.add``,
``conversation_member.remove``, ``conversation_member.change_role``. The target
is the conversation; the metadata carries ``kind``, ``is_private``,
``project_id`` and ``level_rank``, and never the name of a channel: the
workspace audit log lists the events of a conversation only to an admin who can
read it.

Not audited, for subscribers only: the same events of direct and group
conversations, and ``message.create``, ``message.update``, ``message.delete``.
The target of a message event is the message; its metadata is what mirroring
the message elsewhere needs: ``conversation_id``, ``kind``, ``project_id``,
``level_rank``, ``is_private``, ``participant_ids`` (the people of a private
audience, otherwise null), ``exclude_from_memory``, ``seq``, ``author_id`` and
``thread_root_id``. The text is read with ``messages.require_message`` or from
the ``messages`` table by the subscriber, in the same transaction.

Realtime events (``syna.realtime``)
-----------------------------------
To the people who can read the conversation when the event is delivered:

* ``conversation.created``, ``conversation.updated``: ``{"conversation"}``.
* ``membership.added``: ``{"conversation_id", "user_id", "is_manager",
  "conversation"}``; ``membership.updated``: ``{"conversation_id", "user_id",
  "is_manager"}``; ``membership.removed``: ``{"conversation_id", "user_id"}``,
  also sent to the person removed from a private channel.
* ``message.created``, ``message.updated`` (edits and pins): ``{"message"}``,
  always the whole message. An edit or a deletion removes the stored events
  that carried the earlier text, so a client that resumes can receive
  ``message.updated`` for a message it never saw created: it adds it;
  ``message.deleted``: ``{"conversation_id", "message_id", "seq",
  "thread_root_id"}``.
* ``thread.updated``: ``{"conversation_id", "root_id", "reply_count",
  "reply_user_ids", "last_reply_at"}``.
* ``reaction.added``, ``reaction.removed``: ``{"conversation_id",
  "message_id", "emoji", "user_id"}``.
* ``typing`` (ephemeral): ``{"conversation_id", "user_id", "thread_root_id"}``.

To one person, on all their devices:

* ``read.updated``: ``{"conversation_id", "last_read_seq", "unread_count",
  "mention_count"}``: when the person reads or marks as unread, and about a second after
  new messages arrive (one event per person and conversation for a burst of messages,
  only for people with something unread; ``syna.messaging.unread``).
* ``preferences.updated``: ``{"conversation_id", "notify", "muted",
  "muted_until"}``.
* ``notification.created`` and ``notification.read``: see ``syna.notifications``.

To the prior and current readers of a channel: ``access.changed``
``{"workspace_id"}`` when its level or visibility changed. To the people who see a person
(workspace members and guests who share a conversation with them): ``status.changed``
(ephemeral) ``{"user_id", "status", "notifications_paused_until"}``.

What happens to a conversation (someone joins, leaves, is added or removed; a rename,
a change of level or visibility) is a message of the ``system`` kind in its history,
announced as ``message.created``: data in ``message.system``, no text and no author (see
``conversations.record_system``). It is never mirrored, notified, counted as unread or
sent to bots, and no domain event is emitted for it.

Conversations and messages in these events are the same for every recipient:
what depends on the reader (membership, unread counts) is left out and read
from the REST API. A client sends ``{"type": "typing", "conversation_id": ...,
"thread_root_id": ...}`` on the stream while the person types.
"""

CAPABILITIES = ("messaging",)

# The subscribers that keep the memory in step are registered on import.
from syna.messaging import mirror as _mirror  # noqa: E402, F401
