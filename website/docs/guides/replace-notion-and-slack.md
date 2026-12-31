---
title: Replace Notion and Slack with one self-hosted app
nav: Replace Notion and Slack
description: Move the pages and databases of Notion and the history of Slack into one Syna server. What comes in, what stays behind, how long it takes and how to go back.
---

Syna keeps pages, databases and team chat in one app on your own server. This guide moves a team from Notion and Slack in one go. Both moves can be undone, so you can try with your real exports before you decide.

## A move we measured

We generated the exports of a fictional studio in the official format of each tool, and imported both into Syna 0.1.0. The server was a virtual ARM machine on a laptop, with no AI key.

| Export | What was in it | Read and checked in | Imported in |
| --- | --- | --- | --- |
| Notion, "Markdown & CSV" | 423 pages, 2 databases with 300 rows between them | 0.2 seconds | 9 seconds |
| Slack | 5,000 messages in 3 public channels and a private one, with threads and reactions | 6 seconds | 4 seconds |

Nothing was skipped or degraded in the Notion import. The columns of the Projects database, which Notion exports as plain text, came back with a type:

| Column in the CSV | Property in Syna |
| --- | --- |
| Client, a link to a row of the Clients database | Relation |
| Due, such as `March 1, 2026` | Date |
| Hours | Number |
| Invoiced, `Yes` or `No` | Checkbox |
| Status | Select |

A search for words of a page found the page, and a search for words of a message found the messages, with their authors and dates. Then we undid both imports: no page was left in the project, and no imported message could be found.

Your numbers will differ. Exports with many images and files take longer, and those of a real team have more loose ends. The analysis tells you which before anything is created.

## Before you start

- A Syna server. The [quick start](../quick-start.md) takes about ten minutes, and [Installation](../operate/install.md) covers a domain, HTTPS and backups.
- The role of owner or admin in the Syna workspace, for the history of Slack. An editor is enough for Notion.
- In Notion, the right to export the workspace. In Slack, an admin who can export its data.

[Invite people](../admin/people.md) first, with the same email they have in Slack. Their messages are then theirs, and they find their private conversations again.

## 1. Bring the pages and databases of Notion

1. In Notion, export the workspace in the "Markdown & CSV" format, with sub-pages. You get a ZIP file.
2. In Syna, import the ZIP into a project. Uploading it creates nothing yet.
3. Read the analysis: how many pages, databases and files it would create, what would be skipped and why, and how many people could read the result.
4. Confirm.

Sub-pages stay under their page, links between pages keep working, and each database row keeps its page. A database takes up to 5,000 rows and 100 columns. See [Import from Notion or Obsidian](../use/capture-and-import.md#import-from-notion-or-obsidian).

## 2. Bring the history of Slack

1. In Slack, open **Import/Export data** in the settings of the workspace and export the dates you need.
2. In Syna, open **Settings, Chat and calls**, then **Import** beside **History of Slack**, and drop the ZIP.
3. Choose the channels. Public ones are already chosen. For each private one you see who would get in, and who would stay out.
4. Confirm.

Authors, dates, threads and reactions are kept, and up to 100 pins for each channel. Nobody gets a notification. See [Import the history of Slack](../admin/slack-history.md).

## 3. Work with both for a while

You do not have to switch in a day. The [Slack connector](../connectors/slack.md) keeps reading the channels that stay in Slack, so their content can be searched in Syna while people move.

Then tell the team where to look for what:

| In Notion or Slack | In Syna |
| --- | --- |
| Page, sub-page | [Page](../use/pages.md) |
| Database, relation, view | [Database](../use/databases.md) |
| Channel, thread, direct message | [Conversation](../use/conversations.md) |
| Notion AI, search in Slack | [Ask Syna](../use/ask.md), with your own AI key or a local model |
| Page shared to the web | [Public site or page](../use/sites.md) |
| Guest | [Guest](../admin/guests.md) |

## What does not come over

- **From Notion**: permissions, comments, views and automations do not come in. Imported pages take the [level](../concepts/access.md) you choose.
- **From Slack**: apps, workflows and canvases. Files come in only while the link in the archive still works.
- **Calls**: Syna has none of its own. A call opens in Jitsi, in your own video room or in Google Meet.

## If you change your mind

The import of Notion can be undone as a whole for 7 days. The import of Slack can be removed at any time, and what people wrote afterwards stays. Syna also [exports](../use/exports.md) a workspace in formats other tools read, so you are not locked in here either.

## Is it the right move?

Notion and Slack are more mature than Syna, with more integrations, and somebody else runs them for you. Syna makes sense when you want one app in place of two, on your own server, with no price per person. The comparisons with [Notion](/compare/notion/) and [Slack](/compare/slack/) list the differences one by one, with sources.
