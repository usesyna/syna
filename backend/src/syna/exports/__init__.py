"""Workspace exports: Markdown pages, memory as JSON lines, attachments and a manifest.

A workspace owner or admin exports a workspace; a project admin exports a
project. The ``exports.build`` job writes one zip into the blob store:

* ``pages/<project>/<page>.md``: every page in its tree (children in a folder
  named after their parent), with a YAML front matter (id, title, kind,
  project, level, dates, author, the ids it cites and mentions). Citations
  become links to ``memory:<item id>`` and mentions relative links to the
  page's file; a target that is not in the export stays a placeholder. A
  whiteboard or a database shown in a page is a line linking to its file,
  with the same placeholder when the export does not hold it. A
  database also gets ``<database>.csv`` next to it: its rows with their values
  as the requester reads them (``rows_file`` in its front matter); its rows are
  its child pages.
* ``whiteboards/<project>/<title>.json``: the Excalidraw elements of each
  whiteboard, its images as paths under ``attachments/``. A whiteboard kept
  under a page is written next to that page's children instead
  (``pages/<project>/<page>/<title>.json``, ``parent_page_id`` in the file).
* ``memory/items.jsonl``: one memory item per line with its content,
  provenance and level; facts list their evidence.
* ``attachments/<id>/<file name>`` and ``attachments/index.jsonl``.
* ``manifest.json``: format version, counts, levels, projects and members
  (names, emails, roles, clearances; never a secret).

Comments are not exported.

Trust: the export holds what the requester can read when it is built,
computed with the same functions as every read, as their background principal
(``principal_of_user``: a workspace that requires two-step verification is
included when their own tokens would reach it, or when the request itself
satisfied that requirement, as a session opened through single sign-on does:
``Export.two_step_verified``, for that workspace only). Content of a private audience
is only there for a member of that audience. Whether anything was left out is
never said, since that would reveal that it exists: the manifest carries the
same ``access_note`` for everyone. The file is downloaded only by the
requester, through a browser session that reaches the workspace (its two-step
requirement included), while they may still export and still reach all it
holds, until it expires (``SYNA_EXPORT_RETENTION_HOURS``); then the file is
removed. The build records what the file holds (the highest level, the
projects, the private audiences: ``Export.contents``); seeing or downloading
the export checks it against the requester's access of the moment, and answers
404 as for an export that does not exist when any of it is out of reach. A person has at
most two exports being prepared at a time, exports ready or being prepared
are limited per person and per workspace (``SYNA_EXPORT_MAX_READY_PER_PERSON``,
``SYNA_EXPORT_MAX_READY_PER_WORKSPACE``), and an export is at most
``SYNA_EXPORT_MAX_MB`` before compression. The expiry job also removes the
files of the exports folder that no export being prepared or ready refers to
(left by a failed build or by a deleted workspace or account). Requests and downloads are in the
audit log.
"""

CAPABILITIES = ("exports",)
