"""The sample workspace: a small fictional company to try Syna before connecting anything.

The company is built through the services of every domain, never by writing
tables, so that levels, audiences, page mirrors, references, the search index
and the audit log behave exactly as for real content. ``syna.sample.service``:

* ``start_sample_workspace(session, owner, language=)``: the empty company
  workspace, flagged ``is_sample``, recorded in ``sample_workspaces`` (one per
  person) with its state ``creating``;
* ``fill_sample_workspace(session, workspace_id, members=)``: adds the content,
  committing step by step with the progress; the job ``sample.fill`` runs it
  for a sample asked from the web app (``POST /sample-workspace``);
* ``create_sample_workspace(session, owner, language=, members=)``: both, inline;
* ``remove_sample_workspace(session, workspace_id)``: deletes the workspace with
  all its content and files; any workspace that is not a sample is refused;
* ``syna.sample.topup.top_up(session, workspace_id)``: brings a sample workspace
  that already exists up to date (``syna sample top-up``), adding the parts of
  ``contributions.TOPUP`` it lacks and changing nothing that is there.

What the company contains is data: one directory per language under ``data/``,
one YAML file per part. Each part is loaded by a *contribution*, an async
function ``(SampleContext) -> None`` listed in ``CONTRIBUTIONS`` of
``syna.sample.contributions``. A domain that wants to appear in the sample
(databases, comments, channels, automations) adds its YAML file in each
language, writes a contribution that reads ``context.data["<file name>"]`` and
appends it to that list.

A sample created from the web app has its people (``syna.sample.people``): the
personas join as fictional members that nobody can sign in as. The team
conversations, the databases and the pages that embed a whiteboard or a database
view are the newer parts, ``TOPUP``: each is made once with ``syna.sample.content.once``
and recorded in ``sample_workspaces.parts``.

``syna.sample.demo`` is the local demo behind ``syna demo seed`` and
``syna demo remove``: accounts for every persona around the sample company.
"""

CAPABILITIES = ("sample_workspace",)
