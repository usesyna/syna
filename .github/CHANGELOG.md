# Changelog

All notable changes to this project are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

- YouTrack connector: imports issues and comments from the chosen projects, and creates issues and adds comments.

## 0.1.0 (2027-01-12)

First public release, under the GNU AGPL-3.0.

- Pages and sub-pages in a block editor with realtime collaboration, whiteboards, and import from Notion exports, Obsidian vaults and Markdown zips.
- Databases with eight views (table, board, list, calendar, gallery, timeline, chart and form), about 24 property types, CSV import, public forms and automations.
- Team chat with channels, direct messages, threads, bots and incoming webhooks.
- Confidentiality levels on every item, compared with each person's clearance, enforced in one place for search, Ask Syna and MCP.
- Ask Syna: answers with numbered, cited sources, and an agent mode that reads through tools and only proposes writes for a person to confirm.
- MCP server over streamable HTTP at `/mcp`, with personal access tokens or OAuth 2.1 sign-in.
- Connectors for GitHub, Git, Jira, Linear, Confluence, Slack, Gmail, IMAP, Google Drive, Google Calendar, transcripts and webhooks, plus a developer guide for writing your own.
- Skills: versioned instructions for agents, reviewed by a project admin before agents can use them.
- Private projects with named members, public read-only page links, and public websites published from a project.
- Roles (owner, admin, editor, viewer and guest) where editors, viewers and guests can get a different role on a project.
- Bring your own model: Claude, OpenAI, any OpenAI-compatible server, or local models. Syna works without an AI key.
- Self-hosting with Docker Compose, a first-run setup page, documented backup and restore, and an English and Italian interface.
