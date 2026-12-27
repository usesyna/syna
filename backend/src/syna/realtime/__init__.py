"""Realtime: one WebSocket event stream per signed-in person, for every domain.

A domain publishes an event to its *recipients*: a description of who may
receive it, not a list of people. Each API process delivers the event to the
people connected to it who match that description at that moment. Access is
never frozen into an event: it is resolved again at every delivery and at every
replay, so losing access stops the events at once.

Recipients are about delivering events. They are not the private audiences of
``syna.audiences``, which restrict stored content.

Public API
----------
Recipients:

* :func:`to_users`: explicit people, optionally only while they have access to
  a workspace.
* :func:`to_workspace`: every member of a workspace with access.
* :func:`to_project`: everyone who sees content of a project at a level
  (``syna.permissions``).
* :func:`to_recipients` and :func:`register_recipients`: a kind owned by a domain,
  for recipients that are none of the above (the readers of a conversation).
  The resolver receives the connected users and returns the ones who may see
  the target.

Publishing, with the session of the change:

* :func:`publish`: a durable event. It is stored for :data:`EVENT_RETENTION`
  and gets a sequence number, so a client that reconnects receives what it
  missed. Call it after the last write of the change, right before the
  commit (the reason is in its documentation).
* :func:`publish_ephemeral`: an event for whoever is connected (typing,
  presence): small, not stored, without a sequence.
* :func:`forget`: remove the stored events published with a ``subject`` when
  the content they carry is deleted or replaced, so that a replay never brings
  it back.

Both are sent when the transaction commits and vanish if it rolls back. A
payload is the same for every recipient: never put in it what only some of
them may see.

Presence:

* :func:`presence_of`: ``online``, ``away`` or ``offline`` for some users,
  derived from the live connections of every process and from who set
  themselves as away by hand (:func:`set_away`).

Messages from clients:

* :func:`client_message`: register the handler of a message type sent by
  clients over their stream (``@client_message("typing")``).

Protocol
--------
``GET /api/v1/realtime`` upgrades to a WebSocket, authenticated by the session
cookie, or for a bot (``syna.messaging.bots``) by its token in
``Authorization: Bearer`` (``4401`` also when the token is revoked or the bot
deactivated). Every frame is a JSON object ``{"type", "seq", "at", "workspace_id",
"data"}``. ``seq`` is set on durable events, ``hello`` and ``heartbeat``: it is
an opaque cursor (a string, different in every frame, that tells nothing about
the events of other people), and the cursor of a client is the last ``seq`` it
received. Clients never compare or order cursors: events arrive in commit
order. The global sequence stays internal (``hub.cursor_of``, ``hub.seq_of``).

Server frames besides the events of the domains:

* ``hello`` (first frame): ``seq`` is the cursor the stream continues from,
  ``data`` is ``{"user_id", "resumed", "heartbeat_interval"}``. When
  ``resumed`` is false the client loads its state through the REST API;
  everything after ``seq`` then arrives on the stream.
* ``heartbeat`` every :data:`HEARTBEAT_INTERVAL` seconds, with a fresh cursor
  (``seq``): it keeps the cursor of the client current and tells the client the
  stream is alive.
* ``pong``: the answer to a client ``ping``.
* ``error``: a client message was refused, ``data`` is ``{"request", "detail",
  "code", "params"}``: the type of the client message and the fields of an API
  error body (``syna.errors``).
* ``presence.changed`` (ephemeral): ``{"user_id", "presence"}``, to the people
  who see the user in each of their workspaces (:func:`to_person`).
* ``access.changed``: ``{"workspace_id", "project_scope_changed"?}``: what the
  person reaches in the workspace changed, so lists should be loaded again.
  ``project_scope_changed: false`` limits the notification to content access.

Client frames: ``{"type": "ping"}``, ``{"type": "presence", "state": "active" |
"away"}`` and the types registered with :func:`client_message`.

Resuming: connect with ``?cursor=<seq>`` (URL-encoded), using the ``Syna-Realtime-Cursor``
header from ``GET /api/v1/auth/me`` at startup and the last frame on reconnect. If the
events after the cursor are still stored, ``hello`` says ``resumed: true`` and they are
replayed in order, filtered by the access the person has now. Otherwise ``resumed`` is false.

Close codes: ``4401`` the session is missing or has ended (signed out,
password changed, account deactivated): sign in again. ``4408`` the client
read too slowly: reconnect with the cursor. ``1013`` reconnect with the cursor,
at once when the reason is ``Reconnect`` (the person turned two-step
verification on or off), later otherwise (also when the process holds
``STREAM_CONNECTIONS_PER_PROCESS`` streams, or when the ticket of the app is no longer good:
with another one). ``4429`` the person has
``STREAM_CONNECTIONS_PER_PERSON`` streams open on the process, or a stream sent
more frames than ``STREAM_FRAMES_PER_CONNECTION`` (or the person more than
``STREAM_FRAMES_PER_PERSON``) in ``STREAM_FRAMES_WINDOW`` seconds
(``syna.limits``): do not reconnect at once. Presence changes of a stream are
stored at most once per ``STREAM_PRESENCE_INTERVAL``; the last one asked wins.

Revocation: a suspended or removed member stops receiving the events of the
workspace because recipients are resolved at delivery; the stream of an ended
session is closed as soon as the change is committed, and sessions are checked
again at every heartbeat. A session that does not satisfy the two-step
verification a workspace requires receives none of the events of that
workspace. After a change that can revoke access (membership, role, clearance,
project visibility, a conversation member removed, a channel made private or
raised, the level, place or trash of a page, a whiteboard or a memory item, a
private audience, a bot or a token: ``hub._REVOKING``), the frames already
waiting for a slow client are checked again before they are sent, and a
replay running meanwhile resolves its recipients again.
"""

from syna.realtime.hub import Hub, client_message, hub, refresh_access
from syna.realtime.presence import HEARTBEAT_INTERVAL, Presence, presence_of, set_away
from syna.realtime.publishing import EVENT_RETENTION, forget, publish, publish_ephemeral
from syna.realtime.recipients import (
    Recipients,
    register_recipients,
    resolve,
    to_person,
    to_project,
    to_recipients,
    to_users,
    to_workspace,
)

__all__ = [
    "EVENT_RETENTION",
    "HEARTBEAT_INTERVAL",
    "Hub",
    "Presence",
    "Recipients",
    "client_message",
    "forget",
    "hub",
    "presence_of",
    "publish",
    "publish_ephemeral",
    "refresh_access",
    "register_recipients",
    "resolve",
    "set_away",
    "to_person",
    "to_project",
    "to_recipients",
    "to_users",
    "to_workspace",
]

CAPABILITIES = ("realtime",)
