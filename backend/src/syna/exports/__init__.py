"""Workspace exports: Markdown pages, memory as JSON lines, attachments and a manifest.

A workspace owner or admin exports a workspace; a project admin exports a
project. The ``exports.build`` job writes one zip into the blob store:

* ``pages/<project>/<page>.md``: every page in its tree (children in a folder
  named after their parent), with a YAML front matter (id, title, kind,
  project, level, dates, author, the ids it cites and mentions). Citations
  become links to ``memory:<item id>`` and mentions relative links to the
  page's file; a target that is not in the export stays a placeholder.
* ``memory/items.jsonl``: one memory item per line with its content,
  provenance and level; facts list their evidence.
* ``attachments/<id>/<file name>`` and ``attachments/index.jsonl``.
* ``manifest.json``: format version, counts, levels, projects and members
  (names, emails, roles, clearances; never a secret).

Trust: the export holds what the requester can read at their clearance,
computed with the same functions as every read. Content of a private audience
is only there for a member of that audience. Whether anything was left out is
never said, since that would reveal that it exists: the manifest carries the
same ``access_note`` for everyone.
The file is downloaded only by the requester, through a browser session, while
they may still export, until it expires (``SYNA_EXPORT_RETENTION_HOURS``);
then the file is removed. Requests and downloads are in the audit log.
"""

CAPABILITIES = ("exports",)
