"""Skills: reusable agent instructions and scripts, published from a project.

A skill is an object of a project, next to pages and whiteboards, in the Agent
Skills format: an agent name (``slug``), a description saying when to use it,
instructions (``SKILL.md``) and attached text files, scripts included, and small
images. It has
the access of its project and a level: whoever cannot read it gets the same 404
as for a skill that does not exist.

* ``syna.skills.content``: limits (100 KB per text file, 512 KB per png, jpg,
  gif or webp image, 2 MB per skill, 100 skills per project, no archives or other
  binaries), paths, the content hash,
  validation, diffs and the automatic reading of what a script touches.
* ``syna.skills.service``: the draft (autosaved), proposals and their review
  (seen marks, line comments), the four-eyes approval, rollback, suspension,
  trash, duplicates, usage records and the activity.

States of a version: in review, changes requested, approved or withdrawn; the
draft is the working copy. A version is approved by an admin of the project who
did not write it, at a browser, for the exact content hash shown, once every
changed file is marked as seen; what clients receive is the last approved
version, unless it is suspended, as long as its stored content still has the
approved hash. A rollback is a new version that needs an approval; a suspension
needs none, since removing runs nothing.

Events (``syna.events``), all about the target ``skill``: ``skill.create``,
``skill.duplicate``, ``skill.propose``, ``skill.revise``, ``skill.rollback``,
``skill.approve``, ``skill.request_changes``, ``skill.withdraw``,
``skill.suspend``, ``skill.comment``, ``skill.trash``, ``skill.restore``,
``skill.purge`` and ``skill.change_draft`` (not audited). Names, notes and
comments travel in the payload, never in the audit metadata.
"""

CAPABILITIES = ("skills",)
