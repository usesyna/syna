"""A person deletes their own account.

It happens at once and needs nobody else. What opens anything (sessions, tokens, devices,
passkeys, linked accounts), what is theirs alone (drafts, reminders, notifications, what they
captured) and the workspaces they are alone in go. The account stays as a row without name,
address or password, so that what they wrote in shared workspaces is still signed: with
"Deleted account", wherever a name is read (``syna.auth.models.shown_name``).
"""
