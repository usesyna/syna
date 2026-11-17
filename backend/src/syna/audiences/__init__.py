"""Private audiences: content only its participants may read.

An audience is a set of members of one workspace (the participants of a private
channel, of a direct conversation). A content row that carries an
``audience_id`` is visible only to the members of that audience, on top of the
project and level check: the predicate is ``syna.permissions.audience_visible``.
Workspace owners, admins and instance admins get nothing from their role here.

The domain that owns the content owns its audiences and calls
``syna.audiences.service``:

* ``create_audience(session, workspace_id, user_ids=(), direct=False)`` ->
  ``Audience``; ``direct`` for the people of a direct conversation, whose
  content a token limited by project or by level never reaches
* ``set_audience_members(session, audience_id, user_ids)``: replace the members
* ``add_audience_members(session, audience_id, user_ids)``
* ``remove_audience_members(session, audience_id, user_ids)``
* ``list_audience_members(session, audience_id)`` -> user ids
* ``delete_audience(session, audience_id)``: refused while content still carries
  it, so that deleting an audience never makes its content public.

Only members of the workspace can be in an audience, and leaving the workspace
leaves its audiences. Changes emit ``audience.create``,
``audience.change_members`` and ``audience.delete``; those of a ``direct``
audience are not written to the audit log, which must not show who talks to
whom.
"""
