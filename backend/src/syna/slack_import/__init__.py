"""The history of a Slack workspace, brought in from its official export.

An admin uploads the ZIP; a job reads it and says what is inside without writing anything
(``export``); the admin matches people to members and chooses the channels, with the project
and the level of each; a second job writes the messages in batches (``run``), so it resumes
where it stopped, and never writes one twice: the id of a message comes from its
conversation and its time in Slack.

What is private in Slack stays private: a private channel, a direct conversation or a group
becomes a private channel of the people who were in it and whose own account has the address
Slack knows, and of nobody else, the admin included. Matching somebody by hand gives their
messages an author and opens nothing. Imported messages tell nobody: no notification,
unread count, automation, bot or webhook starts from them. The archive is never trusted
(``syna.imports.archive``).
"""
