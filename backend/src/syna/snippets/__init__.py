"""Snippets: texts written once and inserted again, in pages and in messages.

A snippet has a name and a text in Markdown. It belongs to a workspace and is either
personal (``owner_id``), read and changed by that person alone and gone with their
membership, or of the workspace: every member reads it, who may change the settings of the
workspace (its admins) keeps it. Guests have none and read none.

Inserting copies the text where the person is writing: nothing keeps a tie to the snippet,
and changing it changes nothing already written. It is stored text like any other: data,
never an instruction.
"""

CAPABILITIES = ("snippets",)
