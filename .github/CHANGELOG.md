# Changelog

All notable changes to this project are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

## 0.1.0 (2027-01-12)

First public release, under the GNU AGPL-3.0, with no limits on users or features.

### 📝 Pages and databases

- Pages in a block editor with realtime collaboration, comments, suggested edits, history and synced blocks.
- Databases as table, board, list, calendar, gallery, timeline, feed, map, chart and form, with relations, rollups, formulas and dashboards.
- Whiteboards next to pages and inside them.
- Import from Notion, Obsidian, Markdown and CSV, and export of a whole workspace.

### 💬 Team chat

- Channels, direct messages, threads, polls, voice and scheduled messages, guests, bots and webhooks.
- The history of Slack brought in from its export.

### 🤖 AI and agents

- Ask Syna: answers with numbered sources, built only from what the person asking may read.
- An MCP server at `/mcp` for any client, with personal tokens or OAuth 2.1.
- Agents that work in the workspace when mentioned or on a schedule; every run is recorded.
- Skills: versioned instructions that agents receive only once an admin approved them.
- Your own model: Claude, OpenAI, any OpenAI-compatible server or a local one. Syna also works without.

### 🔌 Connectors

- GitHub, Git, Jira, Linear, YouTrack, Confluence, Slack, Gmail, IMAP, Google Drive, Google Calendar, meeting transcripts and webhooks, and a guide to write your own.

### 🔒 Access

- Roles per workspace and project, groups of people, a confidentiality level on every item and a clearance for every person, checked in one place for search, answers and agents.
- Passkeys, two-step verification and single sign-on.

### 🏠 Self-hosting

- A skill that has your assistant install and configure Syna with you.
- Docker Compose on amd64 and arm64, backup and restore, English and Italian, no telemetry.
