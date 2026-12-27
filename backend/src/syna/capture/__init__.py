"""Quick capture: a personal inbox to drop links and text into, and file them later.

Where captures live
-------------------
A capture belongs to a person, not to a workspace: ``captures.owner_id`` and
nothing else. Every endpoint filters on the caller, so no role reaches someone
else's inbox (not workspace owners or admins, not instance admins). A capture
is not content of any project yet, so it is not searchable, citable or
visible to chat and MCP. Filing it creates ordinary content in a project the
person chooses, under the rules of that project (editor role, a level within
their clearance), and removes the capture. This keeps the inbox as private as
an unsent draft and leaves "content cannot move across workspaces" intact:
nothing is moved, the person writes it into one workspace.

Adding to the inbox
-------------------
``POST /capture`` accepts a browser session, a read-write personal access
token, or a *capture token* (``syna_cap_...``), which can only add to its
owner's inbox and works nowhere else (the general authentication does not know
its prefix).

* The bookmarklet (``GET /capture/bookmarklet``) opens the capture page of the
  web app (``/capture/new?url=&title=&text=``) in a small window. That page is
  on the instance's own origin and posts with the person's session, so no
  token is ever placed in a page the person is visiting, and the API needs no
  cross-origin access.
* The share target of the installed web app points at the same page.
* Other clients (a phone shortcut, a script) use a capture token.
* Files (photos, recordings, anything) come with ``POST /capture/files``, at most
  ``limits.CAPTURE_FILES`` for each capture, under the size limit of any upload and with the
  type their content says. They are kept as those of a mail, below.
* A client that may send twice, because an answer was lost, sends the same ``attempt_id``:
  the inbox keeps a receipt of it (``capture_receipts``) and adds nothing the second time.
* Mail sent or forwarded to the person's private capture address, from the address of
  their account (``syna.capture.inbound``). Such a capture keeps its sender and its
  files (``capture_files``, in the blob store); filing it adds the files to the project
  at the level of what was filed, discarding it purges them.

CSRF and CORS: the session cookie is ``SameSite=Lax``, so a cross-site form or
script cannot post with it, and writes that come from another site with it are
refused (``syna.cross_site``). No CORS
headers are added for capture: browsers post from the instance's own pages,
other clients are not browsers.

Reading the page
----------------
When a link comes without selected text, the ``capture.fetch_page`` job reads
it through ``syna.net`` (https or plain http, public addresses only, redirects
followed by hand and checked again, HTML or plain text, at most 2 MB, 20 seconds for the whole
fetch) and keeps the title and the readable text (``syna.capture.extract``,
in a thread, with bounded work). Captured text is untrusted content like any
import.

A person adds at most ``limits.CAPTURES_PER_HOUR_PER_PERSON`` captures an hour
and has at most ``limits.CAPTURE_PENDING_FETCHES_PER_PERSON`` pages being read
at a time (429). A fetch is tried at most three times: the sweeper queues
again only a pending fetch whose job is neither waiting nor running, and one
pending for an hour fails for good.
"""

CAPABILITIES = ("capture",)
