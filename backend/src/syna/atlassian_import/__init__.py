"""Confluence and Jira brought into a workspace from their XML backups.

``model`` says what a backup holds. The readers (``confluence.backup``, ``jira.backup``) fill
it, the writers (``confluence.write``, ``jira.write``) make pages and databases of it, and
``text`` turns the words of one into those of the other. No reader knows Syna, and no writer
knows the format of a backup.
"""
