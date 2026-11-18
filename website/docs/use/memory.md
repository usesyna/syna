---
title: Memory
description: Write notes and facts, review the facts Syna extracts, confirm or report what is wrong, and control who can read each item.
---

The memory is everything Syna knows in a workspace, in one searchable place: tickets, messages and documents imported by connections, uploaded files, notes, facts, and a copy of every page. Search, Ask Syna, rules and agents all read from it, always under the reader's own access. For how the memory is built, see [Memory](../concepts/memory.md).

## What is in the memory

Each memory item is one of three kinds:

| Kind | What it is |
| --- | --- |
| `source` | Something that came in: an item imported by a connection, an uploaded file, text sent through the API, or a note written by hand. |
| `fact` | A short statement, linked to the items it comes from (its evidence). |
| `page` | The copy of a page or a whiteboard, kept in step with it. You change it by editing the page. |

Every item has a project and a confidentiality level, and you only ever see the items you can read. See [Access](../concepts/access.md).

## Write a note

A note is a source you write yourself: a title, a text, an optional link and labels. Editors can write notes. A note takes the default level of its project unless you choose another one within your clearance.

Use a note for something that does not deserve a page: a phone call summary, a link worth keeping, a decision taken in a corridor.

## Facts

A fact is one short statement ("Harbourline renews in March") that points to the items it comes from. Facts come from two places:

- **Extracted** facts (origin `auto`) are proposed by a rule that reads imported items, or written by an agent. They stay labelled as automatic until a person verifies them.
- **Written** facts (origin `manual`) are written by an editor, with the items they rely on as evidence.

A fact always lives in the project of its evidence and takes the highest level among it, so a fact never reveals more than its sources. You cannot lower a fact below the level of its evidence. Evidence from more than one project is refused. See [Trust rules](../concepts/trust-rules.md).

### Review extracted facts

Each project chooses what happens to extracted facts:

- `auto` (the default): extracted facts are saved as approved and marked as automatic.
- `queue`: extracted facts wait in the review inbox until an editor approves them.

Only approved facts are visible in search, Ask Syna and to agents. A pending or rejected fact is seen only by the editors of its project.

The review inbox of a project holds the facts waiting for approval, with an excerpt of their evidence, and the items somebody reported as wrong or outdated. Editors can approve or reject a fact, correct its text first, or decide many facts at once. A decision can be changed later: a rejected fact can still be approved.

Project admins choose the review mode. See [Projects and levels](../admin/projects-and-levels.md).

### Verify a fact

An editor can mark an approved fact as verified: a person checked it against its evidence. Search and Ask Syna show the mark, and both can be limited to verified facts.

A verified fact stays honest:

- Editing a verified fact removes the mark.
- When the evidence of a fact is edited, the fact is flagged as having changed evidence until someone verifies it again.
- When some of its evidence is deleted for good, the fact is flagged as having lost evidence.

### Report something wrong

Anyone who can read an item or a fact can report it as `wrong` or `outdated`, with an optional note of up to 2,000 characters. The report goes to the review inbox of the project, where an editor fixes the item and closes the report, or dismisses it.

## Edit an item

Editors can edit notes, facts and items sent through the API. Items imported by a connection cannot be edited in Syna: change them in their source and the next sync brings the change. A page's copy changes when you edit the page.

## Change the level of an item

Editors can raise the level of an item up to their clearance at any time. Facts derived from it are raised with it when they would otherwise end up below it.

Lowering a level widens the audience, so it is never a side effect: it must be asked for explicitly and is recorded in the audit log. Preview it first to see how many people can read the item now and how many could read it after the change.

## Delete and restore

Editors can move an item to the trash. Its replies go with it, and so do the automatic facts derived from it that nobody verified. Written and verified facts stay.

The trash lists the deleted items of the projects you can edit. Restore an item to bring back what went to the trash with it. A page's copy is restored by restoring the page.

After 30 days in the trash (or what the operator set in `SYNA_TRASH_RETENTION_DAYS`) an item is deleted for good. Its unverified automatic facts are deleted with it; written and verified facts stay and are flagged as having lost evidence. Pages that cited the item show a placeholder.

When an item is deleted in its source, the next sync of its connection moves it to the trash too. If the source shows it again, it comes back.

## For integrations

All routes are under `/api/v1`. To push content into the memory from your own systems, use the ingest API described in [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /memory/items` | What you can read, newest first, with filters (project, kind, source type, author, dates, review status, verified). |
| `POST /memory/items` | Write a note (`kind: "note"`) or a fact (`kind: "fact"` with `evidence_ids`). |
| `GET /memory/items/{item_id}/level-change?level_rank=...` | Preview a level change. |
| `PUT /memory/items/{item_id}/level` | Change the level; `lowering: true` is required to lower it. |
| `PUT /memory/items/{item_id}/verified` | Verify a fact or take the mark back. |
| `POST /memory/items/{item_id}/reports` | Report an item as `wrong` or `outdated`. |
| `GET /memory/review` | The review inbox. |
| `POST /memory/review/decisions` | Approve or reject several facts at once. |
