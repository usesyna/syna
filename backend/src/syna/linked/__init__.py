"""Linked servers: a person works on another Syna server from the window of their own.

A person with an account on two servers adds the second to the first. Their own server is
the go-between: the browser only ever talks to it, and it asks the other one. This package
holds both sides, which every server has.

The person's own server
-----------------------
* ``service``: linking, unlinking and the tokens. Linking is the OAuth flow Syna already
  offers to MCP clients (``syna.oauth``), with a scope of its own and PKCE: the person signs
  in and approves on the other server, which never tells this one their password. The state
  belongs to one browser session and is used once. Tokens are encrypted (``syna.crypto``),
  belong to one person, and never reach the browser or the logs.
* ``client``: the only way out. https at public addresses, through ``syna.net`` (the address
  is checked after it is resolved, and is the one connected to), except the hosts the
  operator lists in ``SYNA_LINKED_ALLOWED_HOSTS``. No redirects, no cookies, only the headers
  written there, an answer in JSON of a limited size within a limited time.
* ``router``: what can be asked. There is no path to forward: each route here makes the one
  call it is for, with ids that are ids, and answers with the fields of ``schemas``, read out
  of what came and nothing else. What the other server sends is untrusted: a page is made
  safe (``document``), a file is a download or one of four image types under a sandbox.

Nothing of the other server is stored: only its address, the name and icon the person gave
it, and what it says of itself.

The other server
----------------
``accepting``: who it is, and the list of its routes a link reaches. A link is an ordinary
access token of the person, limited to those routes and to what they chose when approving.
They see it, and end it, in their settings.

When it stops
-------------
Unlinking, a change of password on either side, a deactivated account, and the switch of
either admin (``linking``, ``linking_hosts``, ``accept_links`` of the instance settings) end
links in the same transaction. What the other server has to be told is sent by a job, and
again until it answers (``LinkedServerRevocation``).

Versions
--------
Servers exchange :data:`PROTOCOL`, the oldest one they still speak and a list of
:data:`ABILITIES`. A screen whose ability the other server does not list is not shown. A
change that an older server would get wrong needs a new protocol number; anything else is a
new ability.

Events: ``linked_server.link``, ``linked_server.unlink`` and ``linked_server.end`` here,
``token.create`` and ``token.revoke`` with ``linked`` on the other server.
"""

from datetime import timedelta

CAPABILITIES = ("linked_servers",)

PROTOCOL = 1
OLDEST_PROTOCOL = 1
ABILITIES = ("browse", "pages", "files", "databases", "edit_rows", "search", "notifications")

ATTEMPT_LIFETIME = timedelta(minutes=10)
# Servers one person may link.
MAX_SERVERS = 20
