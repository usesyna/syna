"""Which way of carrying a backup over this is.

The document of parity makes the plan of an import again, and holds what is in the workspace
against it. After an update of Syna the same backup may be carried in another way, and all of it
would look as if somebody had changed it. The version of the product says nothing of that: most
updates carry a backup as before, and two builds of one version may not.
"""

# One more when the converter or a plan gives something else for the same backup: what is written,
# where, or for whom. ``test_what_a_backup_becomes_has_a_number`` tells when.
EDITION = 1
# Of an import that was stopped and went on after such a change: no plan made now is all of it.
MIXED = 0


def going_on(edition: int | None) -> int:
    """That of an import that starts to write, or goes on: ``edition`` is the one it has."""
    return EDITION if edition in (None, EDITION) else MIXED
