---
title: Exports
description: Take a copy of a workspace or a project in formats other tools understand, holding exactly what you can read.
---

An export is a zip file with a copy of what you can read in a workspace or a project: pages as Markdown, databases as Markdown and CSV, whiteboards as JSON, memory items and facts, and attachments. Use it to keep a copy, to move to another tool, or to hand a project over.

For a single page on paper or as a PDF, use [Print or save as PDF](pages.md#print-or-save-as-pdf) instead.

## Who can export what

| Export | Who | Where |
| --- | --- | --- |
| A workspace | Owners and admins | **Settings**, **Data**, **Export this workspace** |
| A project | Admins of the project (and the workspace's owners and admins) | The project's **Settings** tab, **Export this project** |

## Request and download

Choose **Export this workspace** or **Export this project**. The export is prepared in the background, through the stages *Collecting pages*, *Collecting memory*, *Collecting files* and *Packing the archive*; you can leave the page. When it is ready, **Your exports** lists it with what it holds and **Download**, available until its expiry date.

- Only you can download your export, from a signed-in browser, while you still reach everything it holds. If you lost that access since, it reads "No longer available to you".
- A finished export can be downloaded for 24 hours, then its file is removed (the operator sets this with `SYNA_EXPORT_RETENTION_HOURS`).
- You can have two exports being prepared at a time, and five ready or in preparation; a workspace twenty (`SYNA_EXPORT_MAX_READY_PER_PERSON`, `SYNA_EXPORT_MAX_READY_PER_WORKSPACE`). An export holds at most `SYNA_EXPORT_MAX_MB` megabytes before compression, 2048 by default.

Requests and downloads are recorded in the audit log.

## What is in the file

| Path | What it holds |
| --- | --- |
| `pages/<project>/<page>.md` | Every page in its tree, children in a folder named after their parent, with a front matter (id, title, kind, project, level, dates, author, what it cites and mentions). Citations become links to `memory:<item id>`, page links relative links. |
| `pages/<project>/<database>.md` and `.csv` | Each database, and its rows with their values as you read them. |
| `whiteboards/<project>/<title>.json` | The elements of each whiteboard at the top of a project; a board under a page sits next to that page's children. Images are paths under `attachments/`. |
| `memory/items.jsonl` | One memory item per line, with its content, provenance and level; facts list their evidence. |
| `attachments/` | Every file, with an index. |
| `manifest.json` | The format version, counts, levels, projects and members (names, e-mails, roles, clearances; never a secret). |

## What is left out

- Everything you cannot read when the export is prepared: content above your clearance, private projects you are not in, conversations you are not part of. The file never says whether anything was left out, because that would reveal that it exists. A link to something not in the export stays a placeholder: "(not included in this export)".
- On purpose: comments, your personal Ask Syna conversations, automation rules, public link settings, and the configuration and secrets of connections.
- Conversations themselves: an export holds only what they contributed to the memory, within the conversations you belong to.

To back up a whole instance, the operator uses `syna backup`, not exports: see [Back up and restore](../operate/install.md#back-up-and-restore).
